"""Vocabularies: one per subject, a list of right spellings and what is heard
instead. Kept as JSON next to the transcripts, outside git."""
from __future__ import annotations

import csv
import io
import json
import re
import threading
from pathlib import Path

from app.config import get_config
from app.words import plain

DEFAULT = "general"
_lock = threading.RLock()


class VocabularyError(ValueError):
    pass


def write_json(path: Path, data) -> None:
    """In one move: a full disk or a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    draft.replace(path)


def _folder() -> Path:
    return get_config().project_dir / "output" / "vocabularies"


def _path(vocab_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,60}", vocab_id or ""):
        raise VocabularyError("Vocabulaire introuvable")
    return _folder() / f"{vocab_id}.json"


def load(vocab_id: str) -> dict:
    path = _path(vocab_id)
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    if vocab_id == DEFAULT:
        return {"id": DEFAULT, "name": "Général", "terms": []}
    raise VocabularyError("Vocabulaire introuvable")


def known(vocab_id: str) -> str:
    """Itself, or the general one if it was deleted since."""
    try:
        return vocab_id if _path(vocab_id).is_file() else DEFAULT
    except VocabularyError:
        return DEFAULT


def stamp(vocab_id: str) -> tuple:
    """Changes whenever the terms do."""
    path = _path(known(vocab_id))
    return (path.name, path.stat().st_mtime_ns) if path.is_file() else (path.name, 0)


def _save(vocab: dict) -> dict:
    write_json(_path(vocab["id"]), vocab)
    return vocab


def listing() -> list[dict]:
    ids = {p.stem for p in _folder().glob("*.json")} | {DEFAULT}
    out = [{"id": v["id"], "name": v["name"], "terms": len(v["terms"])} for v in map(load, ids)]
    return sorted(out, key=lambda v: (v["id"] != DEFAULT, v["name"].lower()))


def create(name: str) -> dict:
    name = " ".join(name.split())[:60]
    if not name:
        raise VocabularyError("Donnez un nom au vocabulaire.")
    with _lock:
        taken = {v["name"].lower() for v in listing()}
        if name.lower() in taken:
            raise VocabularyError("Ce vocabulaire existe déjà.")
        base = re.sub(r"[^a-z0-9]+", "-", plain(name)).strip("-")[:50] or "sujet"
        vocab_id, n = base, 2
        while _path(vocab_id).exists() or vocab_id == DEFAULT:
            vocab_id, n = f"{base}-{n}", n + 1
        return _save({"id": vocab_id, "name": name, "terms": []})


def delete(vocab_id: str) -> None:
    if vocab_id == DEFAULT:
        raise VocabularyError("Le vocabulaire général ne se supprime pas.")
    load(vocab_id)
    _path(vocab_id).unlink()


def _clean(text: str) -> str:
    return " ".join(text.replace("**", "").replace("`", "").split()).strip(" «»\"“”")[:80]


def _add(vocab: dict, term: str, heard: list[str]) -> bool:
    term = _clean(term)
    if not term:
        return False
    entry = next((t for t in vocab["terms"] if t["term"] == term), None)
    new = entry is None
    if new:
        entry = {"term": term, "heard": [], "refused": {}}
        vocab["terms"].append(entry)
    for h in filter(None, map(_clean, heard)):
        if h != term and plain(h) not in {plain(x) for x in entry["heard"]}:
            entry["heard"].append(h)
            entry["refused"].pop(plain(h), None)
            new = True
    return new


def learn(vocab_id: str, term: str, heard: list[str]) -> dict:
    with _lock:
        vocab = load(vocab_id)
        if not _clean(term):
            raise VocabularyError("Écrivez le terme à retenir.")
        _add(vocab, term, heard)
        return _save(vocab)


def forget(vocab_id: str, term: str, heard: str | None = None) -> dict:
    """Forget a term, or only one of the ways it is misheard."""
    with _lock:
        vocab = load(vocab_id)
        if heard is None:
            vocab["terms"] = [t for t in vocab["terms"] if t["term"] != term]
        else:
            for t in vocab["terms"]:
                if t["term"] == term:
                    t["heard"] = [h for h in t["heard"] if h != heard]
        return _save(vocab)


def unmute(vocab_id: str, term: str, heard: str) -> dict:
    with _lock:
        vocab = load(vocab_id)
        for t in vocab["terms"]:
            if t["term"] == term:
                t["refused"].pop(heard, None)
        return _save(vocab)


def refusals(vocab_id: str, place: str, pairs: list[tuple[str, str]], refused: bool) -> None:
    """Remember, or take back, that a proposal was refused at `place`. Two
    refusals in different places silence the pair."""
    with _lock:
        vocab, changed = load(vocab_id), False
        for heard, term in pairs:
            for t in vocab["terms"]:
                if t["term"] != term:
                    continue
                places = t["refused"].setdefault(plain(heard), [])
                key = f"{place}/{plain(heard)}"
                if refused and key not in places:
                    places.append(key)
                    changed = True
                elif not refused and key in places:
                    places.remove(key)
                    changed = True
                if not places:
                    t["refused"].pop(plain(heard))
        if changed:
            _save(vocab)


def forget_place(place: str) -> None:
    """A recording was deleted: what was refused in it goes too."""
    with _lock:
        for path in _folder().glob("*.json"):
            vocab, changed = load(path.stem), False
            for t in vocab["terms"]:
                for heard, places in list(t["refused"].items()):
                    left = [p for p in places if not p.startswith(f"{place}/")]
                    if len(left) < len(places):
                        changed = True
                        t["refused"][heard] = left
                    if not left:
                        del t["refused"][heard]
            if changed:
                _save(vocab)


_NOTE = re.compile(r"\s*\([^)]*\)")
_HEADS = {"entendu", "heard", "signifie", "means", "terme", "term", "faux", "juste", "wrong", "right"}


def parse(text: str) -> list[dict]:
    """A glossary as people keep them: a Markdown table « entendu | signifie », a
    CSV, « entendu -> juste », or one right spelling per line."""
    out: list[dict] = []
    for line in text.replace("\ufeff", "").splitlines():
        line = line.strip().strip("|").strip()
        line = re.sub(r"^[-*•]\s+", "", line)
        if not line or re.fullmatch(r"[\s|:;,\t-]+", line) or line.startswith("#"):
            continue
        arrow = re.split(r"\s*(?:->|=>|→|=)\s*", line, maxsplit=1)
        if len(arrow) == 2:
            cells = arrow
        elif "|" in line:
            cells = line.split("|")
        elif any(s in line for s in "\t;"):
            cells = next(csv.reader(io.StringIO(line), delimiter="\t" if "\t" in line else ";"))
        else:
            cells = next(csv.reader(io.StringIO(line)))
        cells = [_clean(_NOTE.sub("", c)) for c in cells]
        if plain(cells[0]) in _HEADS:
            continue
        if len(cells) == 1 or not cells[1]:
            if cells[0]:
                out.append({"term": cells[0], "heard": []})
            continue
        heard = [h for h in map(_clean, re.split(r"\s*[/,]\s*|\s+ou\s+|\s+or\s+", cells[0])) if h]
        out.append({"term": cells[1], "heard": heard})
    return out


def merge(vocab_id: str, entries: list[dict]) -> tuple[dict, int]:
    with _lock:
        vocab = load(vocab_id)
        added = sum(_add(vocab, e["term"], e.get("heard", [])) for e in entries)
        return _save(vocab), added
