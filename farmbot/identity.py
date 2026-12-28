"""Is this the same account? Names and Supercell IDs compared the way OCR
misreads them, for :mod:`farmbot.accounts`.

A name is read a little differently from one look to the next: 0 and O, 1,
l and I, a dot or a space missed. A digit read as another digit isn't one of
those, and many people number their accounts ("Ava 1", "Ava 2"), so names a
digit apart always stay two."""

from __future__ import annotations

import re
import unicodedata

SAME, MARKS, LOOKS, OTHER = 3, 2, 1, 0  # how alike two names read: see names_alike

# Each digit made the letter it looks like, no two digits the same one.
_LOOKS = str.maketrans({"0": "o", "1": "i", "l": "i", "|": "i", "!": "i", "2": "z", "5": "s", "8": "b", "9": "g"})
_PAIRS = (("rn", "m"), ("vv", "w"))
_NUMBER = re.compile(r" \d+$")  # what a name already taken gets: "Ava 2"

_TAG = re.compile(r"#[0289PYLQGRJCUV]{3,12}")  # a player tag: the game's letters only

# The letters of a tag that OCR mixes up, made one (it reads a Q as a 0 every time).
_TAG_LOOKS = str.maketrans({"O": "0", "Q": "0", "D": "0", "U": "V", "B": "8", "Z": "2", "G": "C", "6": "C", "I": "L", "1": "L"})
READ = "~"  # what a tag read off the screen starts with, in place of "#"
TAG_LEAST, TAG_MOST = 6, 12  # letters of a tag read off the screen (fewer: only a part of it)
# Letters it may be off by. Two of 20 accounts on a PC, their tags 8 letters long, are this alike on one PC in
# 6,000 (read just the same: in 450,000; two letters off: in 200), so it only counts with no exact tag to go by.
TAG_OFF = 1
_TAG_LETTERS = set("0289PYLRJCV")  # what's left of a tag's letters, look-alikes made one

KEY_PIECE = 4  # a Supercell ID read in part: at least this many of its letters


def _plain(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def _folded(text: str) -> str:
    text = text.translate(_LOOKS)
    for pair, one in _PAIRS:
        text = text.replace(pair, one)
    return text


def names_alike(a: str, b: str) -> int:
    """How alike two names read: SAME (spaces and case aside), MARKS (dots
    and such aside), LOOKS (with letters OCR mixes up made one), else OTHER."""
    a, b = _plain(a), _plain(b)
    if not a or not b:
        return OTHER
    if a == b:
        return SAME
    a, b = _folded(a), _folded(b)
    marks_a, marks_b = re.sub(r"[\W_]+", "", a), re.sub(r"[\W_]+", "", b)
    if not marks_a or marks_a != marks_b:
        return OTHER
    return LOOKS if a == b else MARKS


def player_tag(text: object) -> str:
    """``text`` as a player tag ("#2PP"), or "" if it isn't one. The game's own
    name for an account: no two have the same, and it never changes."""
    tag = text.strip().upper() if isinstance(text, str) else ""
    return tag if _TAG.fullmatch(tag) else ""


def tag_read(text: str) -> str:
    """The player tag OCR read as ``text`` ("G9QJ8LUYV2"), as one to compare
    ("~90J8LVYV2"; "": not a whole tag). The "#" reads as a letter at times:
    the first one is always it."""
    text = "".join(text.split()).upper()
    letters = re.sub(r"[^0-9A-Z]", "", text[1:]).translate(_TAG_LOOKS)
    return READ + letters if TAG_LEAST <= len(letters) <= TAG_MOST and _TAG_LETTERS.issuperset(letters) else ""


def reads_as(tag: str, reading: str) -> bool:
    """``tag`` reads off the screen as ``reading``, letter for letter."""
    return bool(tag and reading) and tag[1:].translate(_TAG_LOOKS) == reading[1:].translate(_TAG_LOOKS)


def same_tag(a: str, b: str) -> bool:
    """``a`` and ``b`` are one account's tag. Two exact ones: only if equal;
    one read off the screen: a letter or two may be off."""
    if not a or not b or a == b or not (a.startswith(READ) or b.startswith(READ)):
        return bool(a) and a == b
    a, b = a[1:].translate(_TAG_LOOKS), b[1:].translate(_TAG_LOOKS)
    return min(len(a), len(b)) >= TAG_LEAST - 1 and _off(a, b) <= TAG_OFF


def _off(a: str, b: str) -> int:
    """How many letters must be put in, left out or changed to make ``a`` ``b``."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        corner, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            corner, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, corner + (x != y))
    return row[-1]


def without_number(name: str) -> str:
    """"Ava 2" as "Ava": the name a numbered profile was made for (or an
    account really called that: never enough by itself)."""
    return _NUMBER.sub("", name)


def keys_alike(a: str, b: str) -> bool:
    """Two Supercell IDs (as accounts.supercell_key) may be one, read
    differently: letters mixed up, one letter missed, or only a piece of it
    read. Never when it's a digit that differs or is missing."""
    if not a or not b:
        return False
    if _folded(a) == _folded(b):
        return True
    short, long = sorted((a, b), key=len)
    if len(long) == len(short) + 1 and len(short) > KEY_PIECE:
        for i, letter in enumerate(long):
            if long[:i] + long[i + 1:] == short:
                return letter.isalpha() and letter not in "io"  # (0 and 1 are kept as o and i)
    if len(short) >= KEY_PIECE and len(long) >= len(short) + 3 and (long.startswith(short) or long.endswith(short)):
        rest = long.removeprefix(short) if long.startswith(short) else long.removesuffix(short)
        return rest.isalpha() and bool(rest.strip("io"))
    return False
