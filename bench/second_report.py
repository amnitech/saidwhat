"""What the answers already given say about the second round. Nobody listens again.

The places were chosen because the engines of the first round disagreed there: a new
engine is judged on those places only, and its new mistakes elsewhere are not seen.
They are counted, though, as places where it differs from Whisper and nobody listened."""
import json
import re
from pathlib import Path

from audio import RESULTS, terms
from compare import (PIVOT, _load, _said, _same, _words, disagreements, pieces, plain, shown, steps_between, there,
                     word_cards)

NEW = ["whisper_names", "faster", "faster_names"]


def _found(name: str, words: list[dict]) -> int:
    """How many times a name is written in a text."""
    flat = " " + " ".join(p["key"] for p in pieces(words)) + " "
    key = " ".join(re.findall(r"\w+", plain(name)))
    return len(re.findall(f"(?<= ){re.escape(key)}(?= )", flat)) if key else 0


def second_report(folders: list[Path], names: list[str], answers: dict) -> dict:
    """Counts only, no word of a call."""
    score, signals = {}, {}
    calls = []
    for n, folder in enumerate(folders, 1):
        engines = _words(folder)
        if PIVOT not in engines or len(engines) < 2:
            continue
        base, first = engines[PIVOT], pieces(engines[PIVOT])
        extra = {e: d["words"] for e in NEW if (d := _load(folder, e)) and "error" not in d}
        parts = {e: pieces(w) for e, w in extra.items()}
        steps = {e: steps_between(first, parts[e]) for e in extra}
        limits = {e: sorted(w["p"] for w in extra[e])[len(extra[e]) // 10] for e in ("faster",) if len(extra.get(e, [])) >= 50}

        def look(item: dict) -> tuple[dict, dict]:
            """What each engine wrote there, and which signals say « listen to this »."""
            said, unsure = dict(item["said"]), {}
            for e in extra:
                k, m = there(steps[e], len(parts[e]), *item["at"])
                said[e] = _said(extra[e], parts[e], k, m)
                if e in limits and k < m:
                    span = extra[e][parts[e][k]["word"]:parts[e][m - 1]["word"] + 1]
                    unsure[f"{e} hésite"] = min(w["p"] for w in span) < limits[e]
            other = {e: not _same(said[e], said[PIVOT]) for e in said if e != PIVOT}
            fired = {f"{e} diffère": v for e, v in other.items()} | unsure
            if "cohere" in said and "granite" in said:
                fired["cohere et granite d'accord contre whisper"] = other["cohere"] and _same(said["cohere"], said["granite"])
                fired["cohere et granite diffèrent"] = other["cohere"] and other["granite"]
            return said, fired

        items = [i for i in disagreements(engines)[0] if shown(i)]
        for item in items:
            for name, on in look(item)[1].items():
                signals.setdefault(name, dict.fromkeys(("wrong", "wrong_flagged", "right", "right_flagged", "all_flagged"), 0))["all_flagged"] += on
        for card in word_cards(folder, names):
            truth = answers.get(card["id"], {}).get("text")
            if truth is None:
                continue
            said, fired = look(card)
            for e, text in said.items():
                row = score.setdefault(e, {"random": 0, "random_right": 0, "important": 0, "important_right": 0, "better": 0, "worse": 0})
                good, was = _same(text, truth), _same(said[PIVOT], truth)
                row[card["kind"]] += 1
                row[f"{card['kind']}_right"] += good
                row["better"] += good and not was
                row["worse"] += was and not good
            state = "right" if _same(said[PIVOT], truth) else "wrong"
            for name, on in fired.items():
                signals[name][state] += 1
                signals[name][f"{state}_flagged"] += on
        calls.append({
            "call": n, "disagreements_shown": len(items),
            # Same order as the vocabulary, which stays out of the report.
            "names_written": {e: [_found(name, w) for name in names] for e, w in {**engines, **extra}.items()},
            "places_unlike_whisper": {e: len(disagreements({PIVOT: base, e: w})[0]) for e, w in extra.items()},
            "failed": {e: d["error"] for e in NEW if (d := _load(folder, e)) and "error" in d},
        })
    return {"engines": score, "signals_on_whisper": signals, "calls": calls}


if __name__ == "__main__":
    path = RESULTS / "answers.json"
    known = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    where = sorted(p for p in RESULTS.iterdir() if (p / "whisper.json").exists())
    print(json.dumps(second_report(where, terms(), known), ensure_ascii=False, indent=1))
