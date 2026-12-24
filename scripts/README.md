# scripts/

Standalone maintenance scripts. Run them from the repository root, e.g.
`python scripts/lint_translation_import.py ...`.

| Script | Purpose |
| --- | --- |
| `fetch_wordreference_translations.py` | Fills `***` placeholders on either side of a needs-translations import file from WordReference, and harvests related phrases. Needs network access. |
| `lint_translation_import.py` | Checks plain-text import files for problems the app's importer would hide. Takes several files, linted as one, and can write their consolidated, normalized copy. |
| `key_material.py` | Reports on (`status`) or backs up (`backup`) the encryption key store. See the script's docstring. |
| `update_default_blacklist.py` | Makes your blacklist the encrypted default shipped with the app. |

Each script's `--help` lists every option.

## Importing vocabulary

Import files are plain text (`.md` or `.txt`), one `target - source` entry
per line. The target is the language being learned and goes on the left. The
source is the language the translations are in and goes on the right, e.g.
`der Reisepass - passport` for German learned from English.

Both scripts take the target and source languages from `target_language`
and `source_language` in the app config. Pass `--target-language` and (for
the fetch script) `--source-language` to override them. WordReference only
has dictionaries with English on one side, paired with German, French,
Spanish or Italian.

A batch of files to import usually contains these kinds of file, named
however you like:

- **Complete entries**: both sides filled in.
- **Missing source**: target-language entries with `***` on the right,
  e.g. `holprig - ***`.
- **Missing target**: source-language entries with `***` on the left,
  e.g. `*** - greed`.

The paths below are placeholders for those files.

### 1. Fill in the missing translations

Run the fetch script once for each file with `***` entries. The
complete-entries file isn't needed until step 2:

```bash
python scripts/fetch_wordreference_translations.py path/to/missing_source.md
python scripts/fetch_wordreference_translations.py path/to/missing_target.md
```

Each run writes its results to a new file next to the input, here
`missing_source.resolved.md` and `missing_target.resolved.md` (change the
path with `--output`). The input file is not modified. Any `***` the script
couldn't fill is in the `.resolved.md` file, so that is the file to finish by
hand and to pass to step 2.

How it works:

- A row with `***` on the right is looked up target→source and gets the
  source-language glosses. A row with `***` on the left is looked up
  source→target and gets every target-language form the page lists. Forms
  already on the left are kept: `Volksangehöriger, *** - citizen` keeps
  `Volksangehöriger` and adds the rest. One file can contain both kinds of
  row.
- For German, nouns found this way get `der`/`die`/`das` when WordReference
  lists their gender. Other target languages get no article until an entry
  for them is added to the table in the script. Gender is read only from the
  main dictionary tables, so nouns taken from the older editions on a page
  come out without an article. Check nouns in the output.
- Each resolved entry is followed by related phrases from the same
  WordReference page, so the output has more lines than the input.
- The script waits `--delay` seconds (default 5) after each live request, so
  a file with a thousand or more entries takes well over an hour. Use
  `--limit N` to do part of it at a time. Re-running with the same arguments
  reuses the entries already resolved in the output file and continues with
  the rest. Each live request prints one line, e.g.
  `[37/1321] holprig: resolved, 4 phrase(s)`, or just `resolved` when no
  related phrases were added. Rows reused or served from the
  cache move the counter on without printing. A row left as `***` (no result,
  no headword entry, a lookup error) is logged as a warning instead, cached or
  not.
- The output file is written every 10 live lookups (`--save-every N`, `0` for
  only at the end) and when the run finishes, so a stopped run loses at most
  the last few lookups. Re-running with the same arguments continues from the
  saved file.
- Pass `--report-out <file>` to save the summary. It lists every entry still
  left as `***`: misspellings that WordReference can't find, inflected forms,
  words with no headword entry, and `*** - ...` rows whose right side
  contains target-language letters (e.g. `*** - Gießerei` for German), which
  are not looked up. That last check exists only for target languages listed
  in the script.

#### Optional: skip phrases you already have

`--known-targets` takes one or more files that are only read, never filled in
or changed:

```bash
python scripts/fetch_wordreference_translations.py path/to/missing_source.md \
    --known-targets path/to/complete.md
```

A related phrase whose target is already in one of those files is left out of
the output. This makes the output shorter, but any new translations
WordReference had for that phrase are lost. Without the option, step 2 merges
the duplicates it safely can and lists the rest. The option has no effect on
which `***` entries are looked up or how they are filled.

#### Finish the remaining entries

Fix the remaining `***` entries by hand in the `.resolved.md` file. Fixing a
misspelled word in the input and re-running also works. An entry fixed by hand
in the output is kept on the next run. A row with `***` on both sides is
reported as malformed and left unchanged.

### 2. Combine and lint

Pass the complete-entries file and every `.resolved.md` output to the lint
script. It lints them as one consolidated file, in the order given, so
duplicates are found across all of them, and the report names each line by
its original file (`file:line`):

```bash
python scripts/lint_translation_import.py \
    path/to/complete.md path/to/missing_source.resolved.md path/to/missing_target.resolved.md \
    --write-normalized path/to/combined.md --report-out path/to/lint_report.md
```

`--write-normalized` writes the consolidated result, which is the file you
import. The script refuses to write it or the report over one of the inputs.

The report lists:

- **Lines that would be silently dropped**: no ` - ` separator, so the
  importer skips them without a warning.
- **Unresolved `***` placeholders**: rows that would be imported with `***`
  as their text.
- **More than one ` - ` separator**: the importer splits at the first one,
  so the rest of the target ends up in the source (`durchgehend von 9 -
  18.30 geöffnet - open 9 a.m. - 6.30 p.m.`). Keep ` - ` only between the two
  sides. These lines are left out of the checks below and passed through
  `--write-normalized` unchanged.
- **Source side still looks like the target language**: a rough check.
  Review each one; some will be fine. It runs only for target languages
  listed in the script (currently German), and the report says when it was
  skipped.
- **`ibg` typos**: "-ing" mistyped on a phone keyboard, for an English
  source side.
- **"No translation" text saved as the translation**: WordReference's
  `Übersetzung nicht verfügbar` in place of a gloss.
- **Brackets that don't pair up**, on either side.
- **Dictionary labels left in the text**: `(od take)`, `backed-up orders pl`,
  `Zahnpasta f`. German targets only.
- **Broken-off pieces on the target side**: `-ringen` or a single letter such
  as `r` among several forms.
- **Source glosses that look like fragments**: `on`, `of`, `s`, `-er` among
  other glosses. Each would become an accepted quiz answer. Some can be real
  translations of a preposition, so review them. English source side only.
- **Same target with and without an article**: `Sehne` / `die Sehne`, which
  the importer keeps as separate entries.
- **In-file duplicate targets merged**: shown for information. The importer
  merges these the same way.
- **Duplicate targets NOT merged**: the source side of one of the duplicates
  is a sentence or has a comma inside parentheses, so a comma-split merge
  would break it. Combine these into one line by hand.

Fix the problems in the input files and run the same command again until the
report shows nothing you still need to fix. The normalized copy has
consistent spacing and the safe duplicates merged, the same merge the
importer does.

### 3. Review the combined file

The lint catches structural problems, not wrong content. Before importing,
read through the normalized file (or have an LLM review it) for what the lint
can't see:

- **Spelling** on both sides. `dictionary_de.txt` and `dictionary_en.txt`
  in `src/Spracherwerb/data/dictionaries/` are word lists (UTF-8, one word per
  line) to check each side against.
- **Wrong articles**, e.g. `der Beamter` for `der Beamte`.
- **Glosses that don't fit**, e.g. a verb carrying the noun's translations.
- **Fragments the lint doesn't recognize**, left over from WordReference's
  older editions:
  - English pieces that are ordinary words, such as `get` or `down`;
  - German lists broken into pieces like `ung` or `auf`;
  - `(: x)` alternatives, which would display literally.

Fix what you find in a copy of the normalized file. If you change it a lot,
lint the copy again.

### 4. Import

In the app, open the Translations window, make sure the right language pair
is active, click **Import**, and choose the combined file. Entries whose
target already exists in the store are merged with it, and exact duplicates
are skipped. The completion summary shows how many entries were imported,
merged, and skipped. Lines the importer can't parse are not counted, which is
why step 2 checks for them.
