"""Words: how they sound, how common they are, and which ones look wrong.

Nothing here changes a text. It finds places where a term of the vocabulary was
probably said, and a person decides.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache

try:
    from wordfreq import zipf_frequency
except ImportError:  # proposals by sound get stricter without it, see _is_common
    zipf_frequency = None

# Never proposed over: a wrong guess here changes what was agreed.
MEANING = set("ne pas non jamais plus rien sans si oui no not never without yes".split())
_ELISION = re.compile(r"^(?:[ldjmtsnc]|qu|jusqu|lorsqu|puisqu)['’](?=\w)", re.I)
_EDGES = re.compile(r"^[^\w]*|[^\w]*$")
MAX_WINDOW = 4


@lru_cache(maxsize=50_000)
def split_word(word: str) -> tuple[str, str, str]:
    """« l'Urssaf, » gives ("l'", "Urssaf", ",")."""
    core = _EDGES.sub("", word)
    start = word.find(core) if core else 0
    before, after = word[:start], word[start + len(core):]
    elided = _ELISION.match(core)
    if elided:
        before, core = before + elided.group(), core[elided.end():]
    return before, core, after


@lru_cache(maxsize=50_000)
def plain(text: str) -> str:
    """Lower case, no accent: two spellings of one word become equal."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c)).replace("œ", "oe").strip()


_SOUNDS = [(re.compile(a), b) for a, b in [
    (r"[^a-z]", ""), (r"eau|au", "o"), (r"ph", "f"), (r"sch|sh|ch", "S"), (r"ck|qu|q", "k"),
    (r"c(?=[eiy])", "s"), (r"c", "k"), (r"gu(?=[eiy])", "g"), (r"g(?=[eiy])", "j"), (r"h", ""),
    (r"ain|ein|aim", "I"), (r"[iy]n(?![aeiouyn])", "I"), (r"(?:an|en|am|em)(?![aeiouynm])", "A"),
    (r"(?:on|om)(?![aeiouynm])", "O"), (r"ou|oo|w", "u"), (r"ai|ei|ay|ey|ee", "e"),
    (r"y", "i"), (r"z", "s"), (r"x", "ks"), (r"(.)\1+", r"\1"), (r"(?<=..)e$", ""), (r"(?<=..)[tdps]$", ""), (r"g$", "k"),
]]


@lru_cache(maxsize=50_000)
def sound(text: str) -> str:
    """A rough key shared by words that sound alike, in French or in English."""
    key = plain(text)
    for pattern, by in _SOUNDS:
        key = pattern.sub(by, key)
    return key


@lru_cache(maxsize=50_000)
def _is_common(word: str) -> bool:
    if zipf_frequency is None:
        return word.islower()
    return max(zipf_frequency(word, "fr"), zipf_frequency(word, "en")) >= 3.6


@lru_cache(maxsize=50_000)
def _frequency(word: str, language: str) -> float | None:
    """How usual a word is, from 0 (in no dictionary) to 8. None when nothing can tell."""
    if zipf_frequency is None:
        return None
    try:
        here = zipf_frequency(word, language)
    except LookupError:  # a language without a word list: every word would look unknown
        return None
    return max(here, zipf_frequency(word, "fr"), zipf_frequency(word, "en"))


def can_find_strangers(language: str) -> bool:
    return _frequency("a", language) is not None


def find_strangers(words: list[str], breaks: set[int], skip: set[int], known: set[str], language: str = "fr") -> list[dict]:
    """Names and words no dictionary holds, each with every place it was written.
    A name is a capital inside a sentence, on a word that is not an everyday one.
    `known` are the words of the vocabulary, `skip` the places already settled."""
    parts = [split_word(w) for w in words]
    inside, unknown = set(), set()  # keys written like a name; places in no dictionary
    opening = True
    for i, (before, core, after) in enumerate(parts):
        opening = opening or i in breaks
        key = plain(core)
        if len(core) >= 3 and not any(c.isdigit() for c in core) and key not in known and not re.search(r"(.)\1\1", key):
            usual = [f for p in re.split(r"[-'’]", core.lower()) if len(p) >= 3 and (f := _frequency(p, language)) is not None]
            if usual and min(usual) == 0:
                unknown.add(i)
            # Every sentence opens with a capital: there, only a rare word is taken for a name.
            if usual and core[0].isupper() and min(usual) < (2.5 if opening else 4):
                inside.add(key)
        opening = bool(re.search(r"[.!?…:]", after)) or not core
    alone = [i not in skip and (i in unknown or (parts[i][1][:1].isupper() and plain(parts[i][1]) in inside))
             for i in range(len(words))]
    found: dict[str, dict] = {}
    i = 0
    while i < len(words):
        if not alone[i]:
            i += 1
            continue
        last = i
        # "Hayet Bandou" is one name, not two questions.
        while (last + 1 < len(words) and last - i < 2 and alone[last + 1] and last + 1 not in breaks and not parts[last][2]
               and not parts[last + 1][0] and parts[last][1][0].isupper() and parts[last + 1][1][0].isupper()):
            last += 1
        text = " ".join(parts[j][1] for j in range(i, last + 1))
        entry = found.setdefault(text, {"text": text, "name": text[0].isupper(), "places": [], "like": []})
        entry["places"].append({"first": i, "last": last, "before": parts[i][0], "after": parts[last][2]})
        i = last + 1
    # Two writings of one name are the best clue that one is wrong: side by side.
    families: dict[str, list[dict]] = {}
    for entry in found.values():
        key = sound(entry["text"]) or entry["text"]
        near = key if key in families else next((k for k in families if min(len(k), len(key)) >= 4 and _one_edit(k, key)), key)
        families.setdefault(near, []).append(entry)
    for family in families.values():
        family.sort(key=lambda e: -len(e["places"]))
        for entry in family:
            entry["like"] = [e["text"] for e in family if e is not entry]
    order = sorted(families.values(), key=lambda f: (-sum(len(e["places"]) for e in f), f[0]["places"][0]["first"]))
    return [entry for family in order for entry in family]


def rarity(word: str, language: str = "fr") -> float:
    """0 for an everyday word, up to 6 for one nobody uses."""
    if zipf_frequency is None:
        return 0.0 if word.islower() else 4.0
    return max(0.0, 6.0 - zipf_frequency(word, language if language in ("fr", "en") else "fr"))


def _one_edit(a: str, b: str) -> bool:
    """Do two keys differ by a single letter?"""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + 1:] == b[i + 1:] if len(a) == len(b) else a[i:] == b[i + 1:]


def _bones(key: str) -> str:
    return key[:1] + re.sub(r"[aeiouAIO]", "", key[1:])


class _Index:
    """The vocabulary, ready to be looked up window by window."""

    def __init__(self, terms: list[dict]):
        self.known: dict[str, list[dict]] = {}
        self.exact: dict[str, dict] = {}
        self.sounds: dict[str, list[dict]] = {}
        self.by_length: dict[int, list[str]] = {}
        self.bones: dict[str, list[dict]] = {}
        self.muted: set[tuple[str, str]] = set()
        for term in terms:
            for heard in term.get("heard", []):
                self.known.setdefault(plain(heard), []).append(term)
            for heard, places in term.get("refused", {}).items():
                if len(places) >= 2:
                    self.muted.add((heard, term["term"]))
            self.exact.setdefault(plain(term["term"]), term)
            key = sound(term["term"])
            if key not in self.sounds:
                self.by_length.setdefault(len(key), []).append(key)
            self.sounds.setdefault(key, []).append(term)
            if " " in term["term"]:
                self.bones.setdefault(_bones(key), []).append(term)

    def look(self, cores: list[str]) -> tuple[dict, str] | None:
        heard = " ".join(cores)
        key = plain(heard)
        if not key:
            return None
        term = next((t for t in self.known.get(key, []) if (key, t["term"]) not in self.muted), None)
        if term:
            return (term, "known") if heard != term["term"] else None
        if any(c.isdigit() for c in key) or any(plain(c) in MEANING for c in cores):
            return None
        single = len(cores) == 1
        same = self.exact.get(key)
        if same:  # right word, wrong capitals or accents
            if heard == same["term"] or (key, same["term"]) in self.muted or all(_is_common(plain(c)) for c in cores):
                return None
            return same, "spelling"
        said = sound(heard)
        named = heard[0].isupper() and len(said) >= 5  # « Yannick » is common, and still a name
        if single and _is_common(key) and not named:
            return None
        if len(said) < (3 if single else 5):
            return None
        for term in self.sounds.get(said, []):
            if (key, term["term"]) not in self.muted:
                return term, "sound"
        if len(said) >= 6 and not any(_is_common(plain(c)) for c in cores):
            for size in range(max(6, len(said) - 1), len(said) + 2):
                for other in self.by_length.get(size, []):
                    term = self.sounds[other][0]
                    if _one_edit(said, other) and (key, term["term"]) not in self.muted:
                        return term, "sound"
        # A full name: same consonants, other vowels (Maël Carré, Maëlle Quéré).
        if not single and all(c[0].isupper() for c in cores) and len(_bones(said)) >= 4:
            for term in self.bones.get(_bones(said), []):
                if (key, term["term"]) not in self.muted:
                    return term, "sound"
        return None


@lru_cache(maxsize=4)
def _index(terms: str) -> tuple[_Index, dict]:
    """The terms made searchable, with what was already looked up."""
    return _Index(json.loads(terms)), {}


def find_doubts(words: list[str], breaks: set[int], terms: list[dict], skip: set[int]) -> list[dict]:
    """Places where a term was probably said. `breaks` are the indexes that open
    a new segment: a proposal never crosses one. `skip` are words a person has
    already settled."""
    if not terms:
        return []
    index, seen = _index(json.dumps(terms, ensure_ascii=False))
    parts = [split_word(w) for w in words]
    # How far a phrase opened at each word may go: not past a sentence mark, a
    # segment, or a settled word.
    reach = [-1] * (len(words) + 1)
    for i in range(len(words) - 1, -1, -1):
        if i in skip or not parts[i][1]:
            continue
        open_end = not parts[i][2] and i + 1 not in breaks and reach[i + 1] >= 0 and not parts[i + 1][0]
        reach[i] = reach[i + 1] if open_end else i
    found: list[dict] = []
    i = 0
    while i < len(words):
        hit = None
        for last in range(min(reach[i], i + MAX_WINDOW - 1), i - 1, -1):  # the longest match wins
            cores = [parts[j][1] for j in range(i, last + 1)]
            heard = " ".join(cores)
            if heard not in seen:
                seen[heard] = index.look(cores)
            if seen[heard]:
                term, why = seen[heard]
                hit = {
                    "id": f"{i}-{last}-{term['term']}", "first": i, "last": last,
                    "heard": heard, "suggest": term["term"],
                    "text": parts[i][0] + term["term"] + parts[last][2],
                    "why": why, "common": last == i and _is_common(plain(heard)),
                }
                break
        if hit:
            found.append(hit)
            i = hit["last"] + 1
        else:
            i += 1
    return found
