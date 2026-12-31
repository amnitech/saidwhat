"""The reviewed text.

transcript.json is what the machine heard and never changes. review.json is what
a person decided: the text on screen is the first with the second replayed over
it, so everything can be undone.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import Counter
from datetime import datetime
from pathlib import Path

from app import vocabulary
from app.words import can_find_strangers, find_doubts, find_strangers, plain, rarity, split_word
from app.vocabulary import write_json

_locks: dict[str, threading.RLock] = {}
_doubts_cache: dict[str, tuple] = {}
_strangers_cache: dict[str, tuple] = {}
_transcripts: dict[Path, tuple] = {}


class Stale(Exception):
    """Another window changed the text first."""


def lock(job_id: str) -> threading.RLock:
    return _locks.setdefault(job_id, threading.RLock())


def forget(job_id: str) -> None:
    _locks.pop(job_id, None)
    _doubts_cache.pop(job_id, None)
    _strangers_cache.pop(job_id, None)


def spread(text: str, start: float, end: float) -> list[dict]:
    """Words with a guessed time, for a segment that has none of its own."""
    words = text.split()
    total = sum(len(w) + 1 for w in words) or 1
    out, at = [], start
    for w in words:
        until = at + (end - start) * (len(w) + 1) / total
        out.append({"w": w, "s": round(at, 3), "e": round(until, 3)})
        at = until
    return out


def timed_words(seg: dict, text: str) -> list[dict]:
    """The aligned words of a segment. Words the aligner could not place (numbers,
    mostly) sit between their neighbours."""
    raw = [(str(w.get("word", "")).strip(), w.get("start"), w.get("end")) for w in seg.get("words") or []]
    raw = [w for w in raw if w[0]]
    if " ".join(w[0] for w in raw).split() != text.split():
        return spread(text, seg["start"], seg["end"])
    out, i = [], 0
    at = float(seg["start"])
    while i < len(raw):
        if raw[i][1] is not None and raw[i][2] is not None:
            out.append({"w": raw[i][0], "s": round(float(raw[i][1]), 3), "e": round(float(raw[i][2]), 3)})
            at = float(raw[i][2])
            i += 1
            continue
        j = i
        while j < len(raw) and (raw[j][1] is None or raw[j][2] is None):
            j += 1
        until = float(raw[j][1]) if j < len(raw) else float(seg["end"])
        out += spread(" ".join(w[0] for w in raw[i:j]), at, max(at, until))
        at, i = max(at, until), j
    return out


def empty(vocab_id: str = vocabulary.DEFAULT, title: str = "") -> dict:
    return {"rev": 0, "title": title, "title_by": "file", "vocabulary": vocab_id, "entries": [], "redo": []}


def load(folder: Path) -> dict:
    path = folder / "review.json"
    state = empty()
    if path.is_file():
        state.update(json.loads(path.read_text(encoding="utf-8")))
    return state


def save(folder: Path, state: dict) -> None:
    state["rev"] += 1
    write_json(folder / "review.json", state)


def transcript(folder: Path, name: str = "transcript.json") -> dict:
    """What the machine heard. Shared between readers: never change it."""
    path = folder / name
    seen = path.stat()
    key = (seen.st_mtime_ns, seen.st_size)
    cached = _transcripts.get(path)
    if cached and cached[0] == key:
        return cached[1]
    data = json.loads(path.read_text(encoding="utf-8"))
    for seg in data.get("segments", []):
        if not seg.get("words"):
            seg["words"] = spread(seg.get("text", ""), seg["start"], seg["end"])
    while len(_transcripts) >= 4:  # a three-hour call weighs a few megabytes
        _transcripts.pop(next(iter(_transcripts)), None)
    _transcripts[path] = (key, data)
    return data


def decided(state: dict) -> tuple[dict[int, str], dict[int, str], set[str]]:
    """Replay the journal: words changed, voices changed, proposals settled."""
    changes: dict[int, str] = {}
    voices: dict[int, str] = {}
    ids: set[str] = set()
    for entry in state["entries"]:
        changes.update({int(k): v for k, v in entry.get("changes", {}).items()})
        voices.update({int(k): v for k, v in entry.get("voices", {}).items()})
        ids.update(entry.get("ids", []))
    return changes, voices, ids


def project(data: dict, state: dict) -> list[dict]:
    """The segments as corrected. A segment nobody touched is left to the letter."""
    changes, voices, _ = decided(state)
    out, i = [], 0
    for n, seg in enumerate(data.get("segments", [])):
        count = len(seg["words"])
        new = {k: v for k, v in seg.items() if k != "words"}
        if any(j in changes for j in range(i, i + count)):
            words = [changes.get(i + k, w["w"]) for k, w in enumerate(seg["words"])]
            new["text"] = " ".join(w for w in words if w)
        if n in voices:
            new["speaker"] = voices[n]
        out.append(new)
        i += count
    return out


def names(data: dict, state: dict) -> dict[str, str]:
    """The voices, with the names a person gave them."""
    out = dict(data.get("speakers") or {})
    for entry in state["entries"]:
        out.update(entry.get("names", {}))
    return out


def fingerprint(segments: list[dict], speakers: dict) -> str:
    text = json.dumps([[s.get("speaker"), s["text"]] for s in segments] + [speakers], ensure_ascii=False)
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def _flat(data: dict) -> tuple[list[str], set[int], list[tuple]]:
    words, breaks, times = [], set(), []
    for seg in data["segments"]:
        breaks.add(len(words))
        words += [w["w"] for w in seg["words"]]
        times += [(w["s"], w["e"]) for w in seg["words"]]
    return words, breaks, times


def _settled(ids: set[str]) -> set[int]:
    """A refused proposal is settled where it was made, not elsewhere."""
    return {j for d in ids for j in range(int(d.split("-")[0]), int(d.split("-")[1]) + 1)}


def looks_for_strangers(data: dict) -> bool:
    """Whether an empty list means that nothing was found, or that nothing was looked for."""
    return can_find_strangers(data.get("language") or "fr")


def strangers(job_id: str, data: dict, state: dict) -> list[dict]:
    """Names and unknown words nobody has confirmed yet. No vocabulary is needed:
    this is what a new subject has to offer. A pending doubt already asks its question."""
    waiting = doubts(job_id, data, state)
    key = _doubts_cache[job_id][0]
    cached = _strangers_cache.get(job_id)
    if cached and cached[0] == key:
        return cached[1]
    vocab = vocabulary.load(vocabulary.known(state["vocabulary"]))
    changes, _, ids = decided(state)
    words, breaks, times = _flat(data)
    asked = {j for d in waiting for j in range(d["first"], d["last"] + 1)}
    known = {plain(split_word(w)[1]) for t in vocab["terms"] for w in t["term"].split()}
    found = find_strangers(words, breaks, set(changes) | _settled(ids) | asked, known, data.get("language") or "fr")
    for entry in found:
        for p in entry["places"]:
            p["start"], p["end"] = times[p["first"]][0], times[p["last"]][1]
    _strangers_cache[job_id] = (key, found)
    return found


def doubts(job_id: str, data: dict, state: dict) -> list[dict]:
    """What is still to check. Computed, never stored: a term learnt a second
    ago already shows its other occurrences."""
    vocab = vocabulary.load(vocabulary.known(state["vocabulary"]))
    changes, _, ids = decided(state)
    key = (json.dumps(vocab, sort_keys=True), json.dumps(state["entries"], sort_keys=True))
    cached = _doubts_cache.get(job_id)
    if cached and cached[0] == key:
        return cached[1]
    words, breaks, times = _flat(data)
    found = find_doubts(words, breaks, vocab["terms"], set(changes) | _settled(ids))
    counts = {t["term"]: len(t["heard"]) for t in vocab["terms"]}
    for d in found:
        d["start"], d["end"] = times[d["first"]][0], times[d["last"]][1]
        d["variants"] = counts.get(d["suggest"], 0)
    _doubts_cache[job_id] = (key, found)
    return found


def commit(job_id: str, folder: Path, rev: int, op: str, entry: dict | None) -> dict:
    """Add a decision, undo the last one, or redo it."""
    with lock(job_id):
        state = load(folder)
        if rev != state["rev"]:
            raise Stale
        data = transcript(folder)
        total = sum(len(s["words"]) for s in data["segments"])
        if op == "commit":
            clean = _check(entry or {}, total, data)
            if clean["refused"]:
                clean["vocabulary"] = state["vocabulary"]
            state["entries"].append(clean)
            state["redo"] = []
            moved, back = clean, False
        else:
            source, target = ("entries", "redo") if op == "undo" else ("redo", "entries")
            if not state[source]:
                return state
            moved, back = state[source].pop(), op == "undo"
            state[target].append(moved)
        save(folder, state)
        if moved.get("refused"):
            try:
                vocabulary.refusals(moved.get("vocabulary") or state["vocabulary"], job_id, [tuple(p) for p in moved["refused"]], not back)
            except vocabulary.VocabularyError:
                pass  # the vocabulary was deleted since: nothing left to teach
        return state


def _check(entry: dict, total: int, data: dict) -> dict:
    changes, voices = {}, {}
    for k, v in (entry.get("changes") or {}).items():
        if not (str(k).isdigit() and int(k) < total and isinstance(v, str) and len(v) <= 500):
            raise ValueError("Correction invalide")
        changes[str(int(k))] = " ".join(v.split())
    labels = {s.get("speaker") for s in data["segments"]} | set(data.get("speakers") or {})
    for k, v in (entry.get("voices") or {}).items():
        if not (str(k).isdigit() and int(k) < len(data["segments"]) and v in labels and v):
            raise ValueError("Voix invalide")
        voices[str(int(k))] = v
    called = {}
    for k, v in (entry.get("names") or {}).items():
        if k not in labels or not isinstance(v, str):
            raise ValueError("Voix invalide")
        called[k] = " ".join(v.split())[:60]
    ids = [str(i)[:200] for i in entry.get("ids") or []]
    for i in ids:
        bounds = i.split("-")
        if len(bounds) < 3 or not (bounds[0].isdigit() and bounds[1].isdigit()) or int(bounds[1]) >= total:
            raise ValueError("Proposition invalide")
    refused = [[str(a)[:200], str(b)[:200]] for a, b in entry.get("refused") or []]
    if not (changes or voices or ids or called):
        raise ValueError("Rien à enregistrer")
    return {"changes": changes, "voices": voices, "names": called, "ids": ids, "refused": refused,
            "index": int(entry.get("index") or 0), "at": datetime.now().isoformat(timespec="seconds")}


_WEAK = set("""merci bonjour salut accord exactement effectivement voila super parfait okay ouais truc trucs
chose choses fait faire gens hello thanks thing things really going yeah kind""".split())


def local_title(segments: list[dict], language: str) -> str:
    """A title without any model: the words this conversation keeps coming back
    to and that others rarely use."""
    counts: Counter = Counter()
    shown: dict[str, Counter] = {}
    for seg in segments:
        for w in seg["text"].split():
            core = split_word(w)[1]
            key = plain(core)
            if len(key) >= 4 and key.isalpha() and key not in _WEAK:
                counts[key] += 1
                shown.setdefault(key, Counter())[core] += 1
    scored = {k: n * rarity(k, language) for k, n in counts.items() if n > 1 and rarity(k, language) > 0.8}
    best, stems = [], set()
    for k in sorted(scored, key=lambda k: -scored[k]):
        if k[:5] in stems:  # baguette, baguettes
            continue
        stems.add(k[:5])
        best.append(shown[k].most_common(1)[0][0])
        if len(best) == 3:
            break
    if len(best) < 2:
        return ""
    title = ", ".join(best)
    return title[0].upper() + title[1:]
