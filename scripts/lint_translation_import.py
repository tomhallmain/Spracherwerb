#!/usr/bin/env python3
"""Lint (and optionally normalize) a plain-text ``target - source`` import file.

Several input files are linted as one consolidated file, in the order given:
duplicates are found across all of them, ``--write-normalized`` writes the
consolidated result, and the report names each line by its original file.

Plain-text imports (``.txt``, one entry per line) go through
``Spracherwerb.vocabulary.translation_import.lines_to_row_dicts``, which silently drops any line
``split_translation_line`` can't parse -- no dash, a multi-line dictionary
paste split across several dash-less lines, etc. Those lines simply never
reach the app's duplicate/merge handling (``merge_rows_by_target`` /
``index_existing_by_target`` in ``src/Spracherwerb/vocabulary/translation_import.py``), so they are
lost with no warning in the "Import Complete" summary.

This script re-parses a file with the same helpers the app uses, so its
report matches what the real import would (and wouldn't) do, and surfaces
everything that needs a human/LLM look before import:

- lines that ``split_translation_line`` cannot parse at all (would be
  silently dropped)
- unresolved ``***`` placeholders
- lines with more than one `` - `` separator, which the importer splits at the
  first one (left out of the checks below, since their split is wrong)
- entries whose source (right-hand) side still looks like the target
  language rather than a translation (heuristic; always worth a manual
  check; only for target languages in ``_TARGET_MARKERS_BY_LANGUAGE``)
- occurrences of "ibg", a common mobile-keyboard mistype of the "-ing"
  ending (n and b sit next to each other on a phone keyboard), e.g.
  "somethibg" for "something"
- dictionary text saved as the translation ("Übersetzung nicht verfügbar")
- pieces broken off a dictionary entry: English glosses that are only "on" or
  "-er", target forms that are only "-ringen" or "r"
- dictionary labels left in the text ("(od take)", "orders pl", "Zahnpasta f")
- brackets that don't pair up
- the same target both with and without an article, which the importer keeps
  as separate entries
- duplicate targets within the file, via the project's own
  ``merge_rows_by_target`` -- this script does not reimplement dedup, but it
  does refuse to hand a merge to it when that would be unsafe (see below)

``merge_source_texts`` (used by ``merge_rows_by_target`` for every duplicate
target, in both this script and the app's real import path) naively does
``text.split(',')`` and rejoins the deduplicated parts. That is exactly right
for a short synonym list ("dog, canine, puppy") and exactly wrong for a
source text where a comma is doing something other than separating synonyms:
a comma nested inside parentheses ("cereal (e.g. oats, barley)" splits into
"cereal (e.g. oats" and "barley)", tearing the parenthetical in half and
losing the closing paren), or a genuine sentence that happens to contain one
("The dress was so tight, she could barely move."). This script checks each
in-file duplicate-target group for both patterns before merging: groups that
look safe are merged exactly as the app would; groups that don't are left
alone and reported separately, under "duplicate targets NOT merged", for a
human/LLM to resolve by hand.

Nothing here fabricates a translation. Entries that need one are reported,
not guessed.

Usage:
    python scripts/lint_translation_import.py path/to/import.md
    python scripts/lint_translation_import.py complete.md a.resolved.md b.resolved.md --write-normalized combined.md
    python scripts/lint_translation_import.py path/to/import.md --target-language fr
    python scripts/lint_translation_import.py path/to/import.md --write-normalized path/to/import.normalized.md
"""

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO_ROOT), str(REPO_ROOT / "src")]

from Spracherwerb.vocabulary import translation_import  # noqa: E402
from Spracherwerb.config import config  # noqa: E402

# Heuristic only: flags candidates for manual review, not a verdict. Function
# words or letters of the target language on the source side can mean the
# "translation" is still in the target language, e.g. "Getreide - Hafer,
# Gerste, Weizen" with German glosses where English was meant. Target
# languages without an entry skip the check.
_TARGET_MARKERS_BY_LANGUAGE = {
    'de': re.compile(r'[äöüßÄÖÜ]|(?:\b(?:und|oder|kleiner|größer|für|kein|nicht)\b)'),
}

# Text a dictionary page shows where it has no translation.
_UNAVAILABLE_TEXTS = frozenset({'übersetzung nicht verfügbar'})

# Glosses that are only a function word, by source language. They are pieces of
# a longer phrase ("effect, on" from "effect on"), and each would become an
# accepted quiz answer. Words that also translate an entry by themselves
# ("get", "down", "towards") are left out. Languages without an entry skip the
# check.
_FRAGMENT_GLOSSES_BY_LANGUAGE = {
    'en': frozenset({
        'a', 'about', 'at', 'be', 'by', 'for', 'from', 'in', 'of', 'on',
        'out', 's', 'sb', 'sth', 'the', 'to', 'with',
    }),
}
_SOURCE_SUFFIX_RE = re.compile(r'-\w{1,4}')

# "einkreisen, -schließen": the second form lost its stem. The reverse,
# "Akten-", is a regular way to write a prefix and is not flagged.
_TARGET_SUFFIX_RE = re.compile(r'-\w+')

# WordReference labels, by target language. "US" and "UK" are left out: they
# also occur as words and in "also UK: ...".
_SOURCE_LABELS_BY_LANGUAGE = {
    'de': re.compile(r'\b(?:od|umg|akk)\b|\(attr\)|(?<=\w )(?:pl|sg|Br)(?=,|$)'),
}
_TARGET_LABELS_BY_LANGUAGE = {
    'de': re.compile(r'(?<=\w )(?:[mfn]|pl)(?=,|$)'),
}

_IBG_TYPO_RE = re.compile(r'\w+ibgs?\b', re.IGNORECASE)


def _split_parts(text):
    """Split on commas outside brackets."""
    parts = []
    current = []
    depth = 0
    for ch in text:
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth = max(0, depth - 1)
        if ch == ',' and depth == 0:
            parts.append(''.join(current))
            current = []
        else:
            current.append(ch)
    parts.append(''.join(current))
    return [part.strip() for part in parts if part.strip()]


def _brackets_pair_up(text):
    openers = {')': '(', ']': '['}
    stack = []
    for ch in text:
        if ch in '([':
            stack.append(ch)
        elif ch in openers and (not stack or stack.pop() != openers[ch]):
            return False
    return not stack


# A comma-separated word/phrase list is safe for merge_source_texts() to
# split on every comma. Anything ``translation_import.looks_like_prose`` flags
# is a sign that at least one comma in the text is doing something else, and
# the split would corrupt it -- the same check the app's import path now uses
# (see ``translation_import.protect_prose_commas``) to tag such commas before
# they ever reach a naive ``split(',')``.


def _merge_is_risky(source_texts):
    """Whether merge_source_texts() on these texts could corrupt one of them."""
    return any(translation_import.looks_like_prose(text) for text in source_texts)


class Entry:
    """One line of the import file, categorized for the report."""

    def __init__(self, line_no, raw_line, source_file=None):
        self.line_no = line_no
        self.raw_line = raw_line
        self.source_file = source_file
        self.target = None
        self.source = None
        self.original_source = None  # source before duplicates are merged into it
        self.dropped_as_duplicate_of = None  # the Entry it merged into

    @property
    def location(self):
        """``12``, or ``file.md:12`` when several files were linted together."""
        if self.source_file is None:
            return str(self.line_no)
        return f"{self.source_file}:{self.line_no}"

    @property
    def reference(self):
        """The location as it reads mid-sentence: ``line 12`` or ``file.md:12``."""
        if self.source_file is None:
            return f"line {self.line_no}"
        return self.location

    @property
    def parsed(self):
        return self.target is not None

    @property
    def is_blank(self):
        return not self.raw_line.strip()

    @property
    def has_placeholder(self):
        return '***' in self.raw_line

    @property
    def has_multiple_separators(self):
        """More than one ' - ': split_translation_line() splits at the first."""
        return self.raw_line.count(' - ') > 1

    @property
    def has_ibg_typo(self):
        return bool(_IBG_TYPO_RE.search(self.raw_line))

    @property
    def is_checkable(self):
        """Parsed into the two sides its author meant."""
        return self.parsed and not self.has_multiple_separators

    @property
    def has_unavailable_text(self):
        return any(part.casefold() in _UNAVAILABLE_TEXTS
                   for part in _split_parts(self.original_source))

    @property
    def has_unpaired_brackets(self):
        return not (_brackets_pair_up(self.target)
                    and _brackets_pair_up(self.original_source))

    def source_fragments(self, fragment_words):
        """Glosses that are only a function word or a suffix.

        A lone gloss is not a fragment: "to" can be the whole translation.
        """
        parts = _split_parts(self.original_source)
        if len(parts) < 2 or fragment_words is None:
            return []
        return [part for part in parts
                if part.strip('()[] ').casefold() in fragment_words
                or _SOURCE_SUFFIX_RE.fullmatch(part)]

    def target_fragments(self):
        """Target forms that are only a suffix or a single lowercase letter."""
        parts = _split_parts(self.target)
        if len(parts) < 2:
            return []
        return [part for part in parts
                if _TARGET_SUFFIX_RE.fullmatch(part)
                or (len(part) == 1 and part.isalpha() and part.islower())]

    def labels(self, source_re, target_re):
        """Dictionary labels left on either side."""
        found = source_re.findall(self.original_source) if source_re else []
        return found + (target_re.findall(self.target) if target_re else [])

    def looks_untranslated(self, marker_re):
        if not self.parsed or marker_re is None:
            return False
        return bool(marker_re.search(self.source))


def parse_file(lines, source_file=None):
    """Parse every line with the app's own splitter; nothing is skipped here."""
    entries = []
    for line_no, raw_line in enumerate(lines, start=1):
        entry = Entry(line_no, raw_line, source_file)
        split = translation_import.split_translation_line(raw_line)
        if split is not None:
            entry.target, entry.source = split
            entry.original_source = entry.source
        entries.append(entry)
    return entries


def parse_files(paths):
    """Parse *paths* in order into one list of entries.

    Each entry keeps its own file and line number; a single file is numbered
    by line alone. Each file is decoded on its own, so a byte-order mark at
    the start of a later file does not end up mid-text, and a file with no
    final newline cannot run into the next one.
    """
    entries = []
    for path in paths:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
        entries.extend(parse_file(lines, str(path) if len(paths) > 1 else None))
    return entries


def _group_parsed_by_target(entries):
    """Group parsed entries by casefolded target text, preserving file order."""
    groups = {}
    order = []
    for e in entries:
        if not e.parsed or e.has_multiple_separators:
            continue
        key = translation_import.target_identity_key(e.target)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(e)
    return [groups[key] for key in order]


def find_in_file_duplicates(entries):
    """Merge safe duplicate-target groups; leave risky ones alone.

    Only calls ``translation_import.merge_rows_by_target`` -- the exact
    function the app runs on import -- on groups ``_merge_is_risky`` clears,
    so a merge that would happen here matches what the real import would do.
    Risky groups are left completely untouched (no entry gets
    ``dropped_as_duplicate_of`` set) and are returned for the report; nothing
    is merged or dropped on their behalf.

    Returns:
        list[list[Entry]]: the duplicate-target groups judged risky.
    """
    risky_groups = []
    for group in _group_parsed_by_target(entries):
        if len(group) < 2:
            continue
        if len({' '.join(e.source.split()) for e in group}) == 1:
            # Identical sources: keep the first as it is. Nothing is split, so
            # a sentence or a parenthesised comma comes through intact.
            for e in group[1:]:
                e.dropped_as_duplicate_of = group[0]
            continue
        if _merge_is_risky(e.source for e in group):
            risky_groups.append(group)
            continue

        rows = [{'translated_text': e.target, 'source_text': e.source} for e in group]
        merged_source = translation_import.merge_rows_by_target(rows)[0]['source_text']
        group[0].source = merged_source
        for e in group[1:]:
            e.dropped_as_duplicate_of = group[0]

    return risky_groups


def find_article_variants(entries, target_language):
    """Groups of entries whose targets differ only by having an article or not.

    Two different articles are not a match by themselves, since they can mark
    different words ("der See" / "die See"). For German the rest has to start
    with a capital, so "das stimmt" is not matched with "stimmt".
    """
    groups = {}
    for entry in entries:
        if not entry.is_checkable or entry.dropped_as_duplicate_of:
            continue
        article, remainder = translation_import.extract_target_article(
            entry.target, target_language)
        if (translation_import.primary_language_tag(target_language) == 'de'
                and not remainder[:1].isupper()):
            continue
        groups.setdefault(remainder, []).append((bool(article), entry))
    return [
        [entry for _has_article, entry in group]
        for group in groups.values()
        if len({has_article for has_article, _entry in group}) == 2
    ]


def _append_section(lines, header, items, render_item, subtext=None):
    """Append a header + itemized list, but only when there's something to show."""
    if not items:
        return
    lines.append(header)
    if subtext:
        lines.append(subtext)
    for item in items:
        lines.append(render_item(item))
    lines.append("")


def build_report(entries, risky_groups, target_language, source_language=None):
    target_tag = translation_import.primary_language_tag(target_language)
    marker_re = _TARGET_MARKERS_BY_LANGUAGE.get(target_tag)
    source_label_re = _SOURCE_LABELS_BY_LANGUAGE.get(target_tag)
    target_label_re = _TARGET_LABELS_BY_LANGUAGE.get(target_tag)
    fragment_words = _FRAGMENT_GLOSSES_BY_LANGUAGE.get(
        translation_import.primary_language_tag(source_language))
    unparseable = [
        e for e in entries
        if not e.parsed and not e.is_blank and not e.has_placeholder
    ]
    placeholders = [e for e in entries if e.has_placeholder]
    multiple_separators = [e for e in entries if e.has_multiple_separators]
    untranslated_looking = [
        e for e in entries
        if e.parsed and not e.dropped_as_duplicate_of and not e.has_multiple_separators
        and e.looks_untranslated(marker_re)
    ]
    ibg_typos = [e for e in entries if e.has_ibg_typo]
    duplicates = [e for e in entries if e.dropped_as_duplicate_of]

    # Duplicates are included here, each judged on its own line's text, so the
    # report points at the file and line to fix.
    checkable = [e for e in entries if e.is_checkable]
    unavailable = [e for e in checkable if e.has_unavailable_text]
    unpaired_brackets = [e for e in checkable if e.has_unpaired_brackets]
    labelled = [(e, found) for e in checkable
                if (found := e.labels(source_label_re, target_label_re))]
    target_fragments = [(e, found) for e in checkable if (found := e.target_fragments())]
    source_fragments = [(e, found) for e in checkable
                        if (found := e.source_fragments(fragment_words))]
    article_variants = find_article_variants(entries, target_language)

    def render_entry(e):
        return f"    {e.location}: {e.target} - {e.original_source}"

    def render_found(item):
        e, found = item
        return f"    {e.location}: [{' | '.join(found)}] in: {e.target} - {e.original_source}"

    lines = []
    lines.append(f"Parsed {len(entries)} lines.")
    parsed_count = sum(1 for e in entries if e.parsed)
    lines.append(f"  {parsed_count} parsed as target/source entries")
    lines.append(f"  {len(duplicates)} of those duplicate an earlier target (would be merged)")
    if marker_re is None:
        lines.append(
            f"  no untranslated-source check for target language {target_language!r}")
    lines.append("")

    _append_section(
        lines,
        f"Lines that would be SILENTLY DROPPED on import ({len(unparseable)}):",
        unparseable,
        lambda e: f"    {e.location}: {e.raw_line}",
        subtext=(
            "  split_translation_line() found no usable ' - ' separator; "
            "lines_to_row_dicts() skips these with no warning."
        ),
    )

    _append_section(
        lines,
        f"Unresolved '***' placeholders ({len(placeholders)}):",
        placeholders,
        lambda e: f"    {e.location}: {e.raw_line}",
    )

    _append_section(
        lines,
        f"Lines with more than one ' - ' separator ({len(multiple_separators)}):",
        multiple_separators,
        lambda e: f"    {e.location}: {e.raw_line}",
        subtext=(
            "  the importer splits at the first ' - ', so the rest of the target "
            "lands in the source. Keep ' - ' only between target and source, "
            "e.g. write a range inside one side as '9-18.30' or '9 bis 18.30'."
        ),
    )

    _append_section(
        lines,
        f"Entries whose source side still looks like {target_language}, needs a human/LLM check ({len(untranslated_looking)}):",
        untranslated_looking,
        lambda e: f"    {e.location}: {e.target} - {e.source}",
    )

    _append_section(
        lines,
        f"'ibg' typos (likely mistyped \"-ing\", n/b are keyboard neighbors) ({len(ibg_typos)}):",
        ibg_typos,
        lambda e: f"    {e.location}: {e.raw_line}",
    )

    _append_section(
        lines,
        f"Dictionary's \"no translation\" text saved as the translation ({len(unavailable)}):",
        unavailable,
        render_entry,
    )

    _append_section(
        lines,
        f"Brackets that don't pair up ({len(unpaired_brackets)}):",
        unpaired_brackets,
        render_entry,
    )

    _append_section(
        lines,
        f"Dictionary labels left in the text ({len(labelled)}):",
        labelled,
        render_found,
        subtext="  e.g. 'od' (or), 'pl', 'umg', or a gender letter after a noun.",
    )

    _append_section(
        lines,
        f"Target side has broken-off pieces ({len(target_fragments)}):",
        target_fragments,
        render_found,
    )

    _append_section(
        lines,
        f"Source side has glosses that look like fragments ({len(source_fragments)}):",
        source_fragments,
        render_found,
        subtext=(
            "  each gloss becomes an accepted quiz answer. Delete it or rejoin it "
            "to its phrase, unless it is a real translation of the target."
        ),
    )

    _append_section(
        lines,
        f"Same target with and without an article ({len(article_variants)} groups):",
        article_variants,
        lambda group: "    " + "\n      ".join(
            f"{e.location}: {e.target} - {e.original_source}" for e in group),
        subtext="  the importer keeps these as separate entries.",
    )

    _append_section(
        lines,
        f"In-file duplicate targets merged ({len(duplicates)}):",
        duplicates,
        lambda e: f"    {e.location}: {e.target!r} duplicates {e.dropped_as_duplicate_of.reference}",
    )

    if risky_groups:
        risky_entry_count = sum(len(g) for g in risky_groups)
        lines.append(
            f"Duplicate targets NOT merged -- unsafe to comma-split, needs manual "
            f"resolution ({len(risky_groups)} groups, {risky_entry_count} lines):"
        )
        lines.append(
            "  a source text has a comma nested in parens/brackets, reads as a "
            "sentence rather than a short gloss list, or contains a "
            "parenthetical aside (e.g. 'in fact'); merging would corrupt it"
        )
        for group in risky_groups:
            lines.append(f"    {group[0].target!r}:")
            for e in group:
                reason = []
                if translation_import.has_comma_inside_parens(e.source):
                    reason.append('comma inside parens')
                if translation_import.looks_like_sentence(e.source):
                    reason.append('looks like a sentence')
                if translation_import.has_discourse_marker_part(e.source):
                    reason.append('parenthetical aside')
                reason_str = f" [{', '.join(reason)}]" if reason else ""
                lines.append(f"      {e.location}: {e.target} - {e.source}{reason_str}")
        lines.append("")

    return '\n'.join(lines).rstrip('\n')


def build_normalized_lines(entries):
    """Rewrite parseable entries in canonical form; pass everything else through.

    Duplicate targets are dropped in favor of the earlier occurrence (which
    absorbed the merged source glosses). Everything that isn't a clean
    target/source entry -- blanks, '***' placeholders, unparseable lines,
    lines with more than one ' - ', free-text notes -- is passed through unchanged rather than dropped, so a
    human/LLM review pass still has something to act on afterward.
    """
    out = []
    for e in entries:
        if e.dropped_as_duplicate_of:
            continue
        if e.parsed and not e.has_multiple_separators:
            out.append(f"{e.target} - {e.source}")
        else:
            out.append(e.raw_line)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'inputs', type=Path, nargs='+',
        help="plain-text import file(s) to lint; several are linted as one "
             "consolidated file, in the order given")
    parser.add_argument(
        '--target-language',
        default=translation_import.primary_language_tag(config.target_language),
        help="language of the left-hand (target) side (default: target_language "
             "from the app config)",
    )
    parser.add_argument(
        '--source-language',
        default=translation_import.primary_language_tag(config.source_language),
        help="language of the right-hand (source) side (default: source_language "
             "from the app config)",
    )
    parser.add_argument(
        '--write-normalized', type=Path, default=None,
        help="write a normalized copy (canonical spacing, in-file duplicates merged) to this path",
    )
    parser.add_argument(
        '--report-out', type=Path, default=None,
        help="also write the report to this path (in addition to stdout)",
    )
    args = parser.parse_args()

    input_paths = {path.resolve() for path in args.inputs}
    for option, path in (('--write-normalized', args.write_normalized),
                         ('--report-out', args.report_out)):
        if path is not None and path.resolve() in input_paths:
            parser.error(f"{option} {path} is one of the input files; choose another path")

    entries = parse_files(args.inputs)
    risky_groups = find_in_file_duplicates(entries)

    report = build_report(
        entries, risky_groups, args.target_language, args.source_language)
    print(report)
    if args.report_out:
        args.report_out.write_text(report + '\n', encoding='utf-8')

    if args.write_normalized:
        normalized = build_normalized_lines(entries)
        args.write_normalized.write_text('\n'.join(normalized) + '\n', encoding='utf-8')
        print(f"\nWrote normalized copy to {args.write_normalized}")

if __name__ == '__main__':
    main()
