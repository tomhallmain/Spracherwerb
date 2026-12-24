"""Words and phrases that unchecked text must not contain: LLM responses, and
prose fetched from the network. The user's translations and dictionary results
are not checked.

The list in use is the user's own, kept in the encrypted app_info_cache, or
the encrypted default shipped with the app while the user has none.
"""

import csv
import json
import os
import re
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import Iterable, Optional

from Spracherwerb.persistence.app_info_cache import app_info_cache
from lib.app_paths import resource_path
from lib.encryptor import symmetric_decrypt_data_from_file, symmetric_encrypt_data_to_file
from lib.app_info import AppInfo
from lib.logging_setup import get_logger
from lib.translations import _

logger = get_logger(__name__)

DEFAULT_BLACKLIST_FILE = resource_path("library_data", "data", "blacklist_default.enc")
# Keeps the terms out of plain sight in the repo; it is not a secret.
_DEFAULT_PASSPHRASE = f"{AppInfo.APP_IDENTIFIER}_blacklist".encode("utf-8")

_ITEMS_KEY = "tag_blacklist"
_MODE_KEY = "blacklist_mode"

# Accented variants that a base letter in an item also matches.
_ACCENTS = {
    "a": "aàáâãäåāăąǎǟǡǻȁȃȧɐɑ", "A": "AÀÁÂÃÄÅĀĂĄǍǞǠǺȀȂȦɐ",
    "b": "bḃ", "B": "BḂ",
    "c": "cçćĉċč", "C": "CÇĆĈĊČ",
    "d": "dđ", "D": "DĐ",
    "e": "eèéêëēĕėęěȅȇȩɇ", "E": "EÈÉÊËĒĔĖĘĚȄȆȨ",
    "f": "fḟ", "F": "FḞ",
    "g": "gğ", "G": "GĞ",
    "h": "hħ", "H": "HĦ",
    "i": "iìíîïĩīĭįıǐȉȋɨ", "I": "IÌÍÎÏĨĪĬĮİǏȈȊ",
    "j": "jĵ", "J": "JĴ",
    "k": "kķ", "K": "KĶ",
    "l": "lł", "L": "LŁ",
    "m": "mṁ", "M": "MṀ",
    "n": "nñńņňŋ", "N": "NÑŃŅŇŊ",
    "o": "oòóôõöøōŏőǒǫǭǿȍȏȫȭȯȱɵ", "O": "OÒÓÔÕÖØŌŎŐǑǪǬǾȌȎȪȬȮȰ",
    "p": "pṗ", "P": "PṖ",
    "r": "rř", "R": "RŘ",
    "s": "sśŝşš", "S": "SŚŜŞŠ",
    "t": "tþ", "T": "TÞ",
    "u": "uùúûüũūŭůűųǔǖǘǚǜȕȗ", "U": "UÙÚÛÜŨŪŬŮŰŲǓǕǗǙǛȔȖ",
    "v": "vṽ", "V": "VṼ",
    "w": "wŵ", "W": "WŴ",
    "x": "xẋ", "X": "XẊ",
    "y": "yýÿŷ", "Y": "YÝŸŶ",
    "z": "zźżž", "Z": "ZŹŻŽ",
}


# Function words that tell English from the other languages lessons use. Words
# that are common in both, such as "in", "die" and "was", are in neither set.
_ENGLISH_WORDS = frozenset(
    "the of and to is are were been be have has had would could should can not with that this these those "
    "for from by at or but what which who how when where why you your he she it its we they them their "
    "my his her our if than then there because about into out up very some any do does did".split())
_OTHER_WORDS = frozenset(
    "der das den dem des ein eine einen einem einer eines und oder aber nicht ist sind war mit von zu zum zur "
    "auf für im ich du er sie es wir ihr sich auch als wie wenn dass bei nach aus vor "
    "le la les un une et ou est sont dans pour avec sur pas que qui ne ce je tu il elle nous vous au aux du de "
    "el los las una y o en es son con por para se su lo al del "
    "gli uno e è di da che non per sono si nel della".split())
# Where a passage in one language can give way to another: quotes, emphasis,
# brackets, line ends, and the signs between a word and its translation.
_PASSAGE_BREAK = re.compile(r"""[\n;:!?()\[\]{}"„“”«»‚‘*_=/|→]|\s[-–—]+\s|(?<!\w)['’]|['’](?!\w)""")


class BlacklistMode(Enum):
    """What happens to a text that matches: replaced by another, or only logged."""

    REGENERATE = "REGENERATE"
    LOG_ONLY = "LOG_ONLY"


DEFAULT_MODE = BlacklistMode.LOG_ONLY


def _match_accents(pattern: str) -> str:
    """*pattern* with base letters widened to their accented variants, except
    in character classes and escapes."""
    result = []
    i = 0
    while i < len(pattern):
        char = pattern[i]
        end = i + 1
        if char == "\\":
            end = i + 2
        elif char == "[":
            depth = 1
            while end < len(pattern) and depth:
                depth += {"[": 1, "]": -1}.get(pattern[end], 0)
                end += 1
        variants = _ACCENTS.get(char)
        result.append(f"[{variants}]" if variants else pattern[i:end])
        i = end
    return "".join(result)


def _glob_to_regex(pattern: str) -> str:
    """``*`` becomes ``.*`` unless it follows a group; a run of dots counts as
    one, and a dot at the end is dropped."""
    result = []
    previous = ""
    for char in pattern:
        if char == "*":
            result.append("*" if previous == ")" else ".*")
        elif char != ".":
            result.append("." + char if previous == "." else char)
        previous = char
    return "".join(result)


@dataclass(frozen=True)
class BlacklistItem:
    """Raises re.error if *string* or *exception_pattern* is not a valid regex.

    With *use_word_boundary* a match starts at the start of a word; it can end
    anywhere, so "gift" also matches "gifted".
    """

    string: str
    enabled: bool = True
    use_regex: bool = False
    use_word_boundary: bool = True
    # A space also matches any run of punctuation and spaces, or nothing.
    use_space_as_optional_nonword: bool = True
    # Text that also matches this is let through.
    exception_pattern: Optional[str] = None
    # Check only passages recognised as English, since English terms can match
    # harmless words of another language.
    english_only: bool = False
    _pattern: re.Pattern = field(init=False, repr=False, compare=False)
    _exception: Optional[re.Pattern] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if self.use_regex:
            pattern = _match_accents(self.string)
            if self.use_space_as_optional_nonword:
                pattern = re.sub(r"\s+", lambda _match: r"(\W)*", pattern)
            pattern = _glob_to_regex(pattern)
        else:
            object.__setattr__(self, "string", self.string.lower())
            if self.use_space_as_optional_nonword:
                pattern = r"(?:\W)*".join(re.escape(word) for word in self.string.split())
            else:
                pattern = re.escape(self.string)
            pattern = _match_accents(pattern)
        if self.use_word_boundary:
            pattern = r"(^|\W)" + pattern
        object.__setattr__(self, "_pattern", re.compile(pattern, re.IGNORECASE))
        exception = re.compile(self.exception_pattern, re.IGNORECASE) if self.exception_pattern else None
        object.__setattr__(self, "_exception", exception)

    def matches(self, text: str) -> bool:
        return bool(self._pattern.search(text)) and not (self._exception and self._exception.search(text))

    def to_dict(self) -> dict:
        return {name: getattr(self, name) for name in FIELD_NAMES}

    @classmethod
    def from_dict(cls, data: dict) -> "BlacklistItem":
        """Raises ValueError if *data* names no string. Unknown keys, and
        flags that are not booleans, are ignored."""
        string = data.get("string")
        if not isinstance(string, str) or not string.strip():
            raise ValueError(_("Blacklist entry without text: {0}").format(data))
        flags = {name: data[name] for name in FLAG_NAMES if isinstance(data.get(name), bool)}
        exception = data.get("exception_pattern")
        return cls(string, exception_pattern=exception if isinstance(exception, str) and exception else None, **flags)


FIELD_NAMES = tuple(f.name for f in fields(BlacklistItem) if f.init)
FLAG_NAMES = tuple(name for name in FIELD_NAMES if name not in ("string", "exception_pattern"))


def _segments(text: str) -> "list[str]":
    """The parts of *text* checked on their own: split at commas and, in a
    second pass, at full stops, without surrounding brackets."""
    parts = (part.strip().lstrip("([ ").rstrip(")] ") for part in text.split(",") + text.split("."))
    return list(dict.fromkeys(part for part in parts if part))


def _is_english(passage: str) -> bool:
    """Whether English function words outnumber those of other languages. A
    passage with none, such as a single word, does not count as English."""
    words = re.findall(r"\w+", passage.lower())
    english = sum(word in _ENGLISH_WORDS for word in words)
    return english > sum(word in _OTHER_WORDS for word in words)


def _english_passages(text: str) -> "list[str]":
    passages = (passage.strip() for segment in _segments(text) for passage in _PASSAGE_BREAK.split(segment))
    return [passage for passage in dict.fromkeys(passages) if _is_english(passage)]


def _parse_items(entries: Iterable) -> "list[BlacklistItem]":
    """Items from strings and dicts; an entry that cannot be read is logged
    and left out."""
    items = []
    for entry in entries:
        try:
            items.append(BlacklistItem.from_dict({"string": entry} if isinstance(entry, str) else entry))
        except (AttributeError, ValueError, re.error) as e:
            logger.warning(_("Skipped an invalid blacklist entry: {0}").format(e))
    return items


class Blacklist:
    """Process-wide list. The list object is replaced on each change, never
    altered, because lesson threads read it while the UI edits it."""

    _items: "list[BlacklistItem]" = []
    _mode = DEFAULT_MODE

    # -- Contents -----------------------------------------------------------

    @classmethod
    def items(cls) -> "list[BlacklistItem]":
        """Sorted by text. Not to be altered."""
        return cls._items

    @classmethod
    def set_items(cls, items: Iterable[BlacklistItem]) -> None:
        """Of several items with the same text the last is kept."""
        by_string = {item.string: item for item in items}
        cls._items = sorted(by_string.values(), key=lambda item: item.string.lower())

    @classmethod
    def add(cls, *items: BlacklistItem) -> None:
        """Items replace existing ones with the same text."""
        cls.set_items([*cls._items, *items])

    @classmethod
    def remove(cls, string: str) -> None:
        cls.set_items(item for item in cls._items if item.string != string)

    @classmethod
    def mode(cls) -> BlacklistMode:
        return cls._mode

    # -- Storage ------------------------------------------------------------

    @classmethod
    def uses_default(cls) -> bool:
        """An empty list of the user's own is not the default."""
        return app_info_cache.get(_ITEMS_KEY) is None

    @classmethod
    def load(cls) -> None:
        """Load the user's list, or the default if there is none."""
        try:
            cls._mode = BlacklistMode(app_info_cache.get(_MODE_KEY, DEFAULT_MODE.value))
        except ValueError:
            cls._mode = DEFAULT_MODE
        if not cls.uses_default():
            cls.set_items(_parse_items(app_info_cache.get(_ITEMS_KEY)))
            return
        try:
            cls.set_items(cls.read_default())
        except Exception as e:
            cls.set_items([])
            logger.error(_("The default blacklist could not be loaded, so nothing is filtered: {0}").format(e))

    @classmethod
    def save(cls) -> None:
        """Store the current list as the user's own."""
        app_info_cache.set(_ITEMS_KEY, [item.to_dict() for item in cls._items])
        app_info_cache.store()

    @classmethod
    def set_mode(cls, mode: BlacklistMode) -> None:
        cls._mode = mode
        app_info_cache.set(_MODE_KEY, mode.value)
        app_info_cache.store()

    @classmethod
    def restore_default(cls) -> None:
        """Discard the user's list. Raises, changing nothing, if the default
        cannot be read."""
        cls.set_items(cls.read_default())
        app_info_cache.set(_ITEMS_KEY, None)
        app_info_cache.store()

    @staticmethod
    def read_default() -> "list[BlacklistItem]":
        data = symmetric_decrypt_data_from_file(DEFAULT_BLACKLIST_FILE, _DEFAULT_PASSPHRASE)
        return _parse_items(json.loads(data.decode("utf-8")))

    @staticmethod
    def write_default(items: Iterable[BlacklistItem]) -> None:
        """Replace the default shipped with the app."""
        data = json.dumps([item.to_dict() for item in items], ensure_ascii=False).encode("utf-8")
        symmetric_encrypt_data_to_file(data, DEFAULT_BLACKLIST_FILE, _DEFAULT_PASSPHRASE)

    # -- Matching -----------------------------------------------------------

    @classmethod
    def find_matches(cls, text: str, exempt_text: str = "") -> "dict[str, str]":
        """The parts of *text* that match, each with the item it matches.
        Items that also match *exempt_text* are ignored."""
        any_language = [item for item in cls._items if item.enabled and not item.english_only]
        english_only = [item for item in cls._items if item.enabled and item.english_only]
        checks = [(segment, any_language) for segment in _segments(text)]
        checks += [(passage, english_only) for passage in _english_passages(text)]
        exempt_segments = _segments(exempt_text)
        exempt = {}
        found = {}
        for part, items in checks:
            for item in items:
                if not item.matches(part):
                    continue
                if item not in exempt:
                    exempt[item] = any(item.matches(segment) for segment in exempt_segments)
                if not exempt[item]:
                    found[part] = item.string
                    break
        return found

    @classmethod
    def accepts(cls, text: str, source: str, exempt_text: str = "") -> bool:
        """Whether *text* may be used, logging what it matches. *source* names
        its origin in the log. For *exempt_text* see find_matches."""
        matches = cls.find_matches(text, exempt_text)
        if not matches:
            return True
        items = ", ".join(sorted(set(matches.values())))
        if cls._mode is BlacklistMode.LOG_ONLY:
            logger.info(_("Text matches the blacklist ({0}): {1}").format(source, items))
            return True
        logger.info(_("Rejected text that matches the blacklist ({0}): {1}").format(source, items))
        return False

    # -- Import and export --------------------------------------------------

    @classmethod
    def import_file(cls, path: str) -> int:
        """Merge the items of a CSV, JSON or text file into the list; returns
        how many were read. The caller saves.

        JSON is a list of strings or objects. CSV has a header naming any of
        FIELD_NAMES, or a single column without one. Text has one item per
        line; lines starting with # are comments.
        """
        extension = os.path.splitext(path)[1].lower()
        with open(path, encoding="utf-8-sig", newline="" if extension == ".csv" else None) as f:
            if extension == ".json":
                entries = json.load(f)
                if not isinstance(entries, list):
                    raise ValueError(_("The JSON file does not contain a list."))
            elif extension == ".csv":
                entries = cls._read_csv(f)
            else:
                lines = (line.strip() for line in f)
                entries = [line for line in lines if line and not line.startswith("#")]
        items = _parse_items(entries)
        cls.add(*items)
        return len(items)

    @staticmethod
    def _read_csv(f) -> list:
        rows = [row for row in csv.reader(f) if any(cell.strip() for cell in row)]
        if not rows or "string" not in rows[0]:
            return [row[0].strip() for row in rows]
        entries = []
        for row in rows[1:]:
            entry = dict(zip(rows[0], row))
            for name in FLAG_NAMES:
                if name in entry:
                    entry[name] = entry[name].strip().lower() in ("true", "t", "1", "yes")
            entries.append(entry)
        return entries

    @classmethod
    def export_file(cls, path: str) -> None:
        """CSV and JSON keep every option; text keeps the strings, disabled
        ones as comments."""
        extension = os.path.splitext(path)[1].lower()
        with open(path, "w", encoding="utf-8", newline="" if extension == ".csv" else None) as f:
            if extension == ".json":
                json.dump([item.to_dict() for item in cls._items], f, indent=2, ensure_ascii=False)
            elif extension == ".csv":
                writer = csv.DictWriter(f, FIELD_NAMES)
                writer.writeheader()
                writer.writerows(item.to_dict() for item in cls._items)
            else:
                f.writelines(f"{'' if item.enabled else '# '}{item.string}\n" for item in cls._items)
