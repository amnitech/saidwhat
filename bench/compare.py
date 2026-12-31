"""Where do the engines disagree, and who was right once someone has listened?

Only the disagreements are shown: a mistake every engine makes stays unseen, and
the report says so."""
import hashlib
import json
import random
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

SPEECH = ["whisper", "cohere", "granite", "granite_names"]
VOICES = ["voices_pyannote31", "voices_community1", "voices_nemotron"]
PIVOT = "whisper"
FILLERS = set("euh heu hum hmm mm mmh ah oh uh um bah ben".split())
NEGATIONS = set("ne pas non jamais rien sans not no never without".split())
AT_RANDOM, IMPORTANT, TURNS = 15, 10, 20
# Past this, a "disagreement" is a whole passage heard differently (a translation, a
# missed sentence), not a word to choose: it is counted, never shown.
MAX_WORDS = 6


def too_long(item: dict) -> bool:
    return any(len(t.split()) > MAX_WORDS for t in item["said"].values())


# Words of hesitation, which a clean transcript drops: they never decide a card.
HESITATIONS = FILLERS | set("yeah ouais ok okay bon voila genre quoi like".split())


def _collapse(tokens: list[str]) -> list[str]:
    """Drop hesitations and words said twice in a row ("je je", "il faut il faut")."""
    out: list[str] = []
    for t in (t for t in tokens if t not in HESITATIONS):
        out.append(t)
        for n in range(4, 0, -1):
            if len(out) >= 2 * n and out[-n:] == out[-2 * n:-n]:
                del out[-n:]
                break
    return out


def only_repeats(item: dict) -> bool:
    """The engines differ only by a stutter or a filler, which a clean transcript drops."""
    words = lambda t: re.findall(r"\w+", plain(t))
    around = words(item["before"]), words(item["after"])
    heard = {tuple(_collapse(around[0] + words(t) + around[1])) for t in item["said"].values()}
    if len(heard) == 1:
        return True
    # A restart ("it's it it's", "the in the in"): no version brings a word that is
    # not already said just around it.
    near = set(around[0][-4:] + around[1][:4]) | HESITATIONS
    return all(set(words(t)) <= near for t in item["said"].values())


def shown(item: dict) -> bool:
    return not too_long(item) and not only_repeats(item)


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower().replace("œ", "oe").replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def pieces(words: list[dict]) -> list[dict]:
    """One entry per compared word: « l'Urssaf, » gives l and urssaf."""
    out = []
    for at, word in enumerate(words):
        for part in re.findall(r"\w+", plain(word["w"])):
            if part not in FILLERS:
                out.append({"key": part, "word": at})
    return out


def _said(words: list[dict], parts: list[dict], a: int, b: int) -> str:
    """The words as written, for a range of compared words."""
    if a >= b:
        return ""
    return " ".join(w["w"] for w in words[parts[a]["word"]:parts[b - 1]["word"] + 1])


def _same(a: str, b: str) -> bool:
    flat = lambda t: "".join(re.findall(r"\w+", plain(t)))
    return flat(a) == flat(b)


def steps_between(first: list[dict], second: list[dict]) -> list[tuple]:
    return SequenceMatcher(None, [p["key"] for p in first], [p["key"] for p in second], autojunk=False).get_opcodes()


def there(steps: list[tuple], length: int, a: int, b: int) -> tuple[int, int]:
    """A range of the pivot, in another engine. A word cut in two keeps both sides."""
    low = high = None
    for op, i, j, k, m in steps:
        if op == "equal":
            if i <= a <= j:
                low = k + a - i if low is None else low
            if i <= b <= j:
                high = k + b - i
        else:
            # Inside a longer change, its whole extent is the honest answer.
            if i <= a < j or i == a:
                low = k if low is None else low
            if i < b <= j or j == b:
                high = m
    return (low if low is not None else 0), (high if high is not None else length)


def disagreements(engines: dict[str, list[dict]], pivot: str = PIVOT) -> tuple[list[dict], int]:
    """Places where at least one engine differs from the pivot, near ones merged."""
    base, parts = engines[pivot], {n: pieces(w) for n, w in engines.items()}
    keys = [p["key"] for p in parts[pivot]]
    steps = {n: steps_between(parts[pivot], parts[n]) for n in engines if n != pivot}
    spans = sorted((a, b) for ops in steps.values() for op, a, b, _, _ in ops if op != "equal")
    merged: list[list[int]] = []
    for a, b in spans:
        # An insertion has no width in the pivot: its neighbours show where it goes.
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])

    out = []
    for a, b in merged:
        # One word of context when the pivot has nothing there.
        said = {pivot: _said(base, parts[pivot], a, b)}
        where = {pivot: _range(parts[pivot], a, b)}
        for name in steps:
            k, m = there(steps[name], len(parts[name]), a, b)
            said[name] = _said(engines[name], parts[name], k, m)
            where[name] = _range(parts[name], k, m)
        if all(_same(said[pivot], t) for t in said.values()):
            continue
        start, end = _times(base, parts[pivot], a, b)
        out.append({
            "s": start, "e": end, "said": said, "where": where, "at": [a, b],
            "before": _said(base, parts[pivot], max(0, a - 8), a),
            "after": _said(base, parts[pivot], b, min(len(keys), b + 8)),
        })
    return out, len(keys)


def _range(parts: list[dict], a: int, b: int) -> list[int]:
    return [parts[a]["word"], parts[b - 1]["word"] + 1] if a < b else []


def _times(words: list[dict], parts: list[dict], a: int, b: int) -> tuple[float, float]:
    """When it was said: the nearest known times around the range."""
    first = parts[a]["word"] if a < len(parts) else len(words)
    last = parts[b - 1]["word"] if b > a else first - 1
    start = next((w["e"] for w in reversed(words[:first]) if w.get("e") is not None), 0.0)
    end = next((w["s"] for w in words[last + 1:] if w.get("s") is not None), None)
    if end is None:
        end = max([w["e"] for w in words if w.get("e") is not None] or [start]) + 5
    return round(start, 2), round(max(end, start), 2)


def matters(item: dict, names: list[str]) -> bool:
    """A name, a number or a negation: what changes the meaning."""
    wanted = {w for n in names for w in re.findall(r"\w+", plain(n)) if len(w) > 2}
    seen = [set(re.findall(r"\w+", plain(t))) for t in item["said"].values()]
    differ = set().union(*seen) - set.intersection(*seen)
    if differ & (wanted | NEGATIONS) or any(any(c.isdigit() for c in w) for w in differ):
        return True
    # A capital that does not follow a full stop looks like a name.
    inside = not item["before"].rstrip().endswith((".", "?", "!", "…")) and item["before"]
    return any(w[0].isupper() and plain(w.strip(".,;:!?")) in differ
               for t in item["said"].values() for i, w in enumerate(t.split()) if inside or i > 0)


def _id(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


def _load(folder: Path, name: str) -> dict | None:
    path = folder / f"{name}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _words(folder: Path) -> dict[str, list[dict]]:
    found = {n: _load(folder, n) for n in SPEECH}
    return {n: d["words"] for n, d in found.items() if d and "error" not in d}


def word_cards(folder: Path, names: list[str]) -> list[dict]:
    """The places to listen to: some at random, which measure, and the important ones."""
    engines = _words(folder)
    if PIVOT not in engines or len(engines) < 2:
        return []
    items, _ = disagreements(engines)
    items = [i for i in items if shown(i)]
    for item in items:
        item["id"] = _id(folder.name, item["s"], item["e"], *item["said"].values())
        item["matters"] = matters(item, names)
    luck = random.Random(folder.name)
    order = sorted(items, key=lambda i: i["id"])
    luck.shuffle(order)
    chosen = {i["id"]: {**i, "kind": "random"} for i in order[:AT_RANDOM]}
    more = [i for i in order if i["matters"] and i["id"] not in chosen][:IMPORTANT]
    chosen.update({i["id"]: {**i, "kind": "important"} for i in more})
    return sorted(chosen.values(), key=lambda i: i["s"])


def choices(item: dict) -> list[str]:
    """What was written, once each, in an order that does not say who wrote it."""
    out: list[str] = []
    for text in item["said"].values():
        if not any(_same(text, o) for o in out):
            out.append(text)
    random.Random(item["id"]).shuffle(out)
    return out


# ---------- voices ----------

def _grid(turns: list[dict], length: float, step: float = 0.1) -> list[frozenset]:
    out = [set() for _ in range(int(length / step) + 1)]
    for t in turns:
        for i in range(int(t["s"] / step), min(len(out), int(t["e"] / step) + 1)):
            out[i].add(t["who"])
    return [frozenset(x) for x in out]


def rename(turns: list[dict], base: list[dict], length: float) -> list[dict]:
    """Give the voices of one model the names of another, by the time they share."""
    a, b, shared = _grid(turns, length), _grid(base, length), {}
    for x, y in zip(a, b):
        for i in x:
            for j in y:
                shared[i, j] = shared.get((i, j), 0) + 1
    # The best pairing overall, not the best pair first: that one can wrong the others.
    theirs = sorted({j for _, j in shared})
    best = {frozenset(): (0, {})}
    for i in sorted({i for i, _ in shared}):
        grown = dict(best)
        for used, (score, pairs) in best.items():
            for j in theirs:
                key, now = used | {j}, score + shared.get((i, j), 0)
                if j not in used and shared.get((i, j)) and now > grown.get(key, (-1,))[0]:
                    grown[key] = (now, {**pairs, i: j})
        best = grown
    names = max(best.values(), key=lambda v: v[0])[1]
    extra = 0
    for t in turns:
        if t["who"] not in names:
            extra += 1
            names[t["who"]] = f"+{extra}"
    return [{**t, "who": names[t["who"]]} for t in turns]


def voice_cards(folder: Path) -> dict:
    """The moments the models give to different people, and a sample of each voice."""
    found = {n: _load(folder, n) for n in VOICES}
    turns = {n: d["turns"] for n, d in found.items() if d and "error" not in d and d["turns"]}
    if len(turns) < 2:
        return {"samples": [], "cards": []}
    base = next(n for n in VOICES if n in turns)
    length = max(t["e"] for ts in turns.values() for t in ts)
    turns = {n: ts if n == base else rename(ts, turns[base], length) for n, ts in turns.items()}
    label = {who: f"Voix {i}" for i, who in enumerate(dict.fromkeys(t["who"] for t in sorted(turns[base], key=lambda t: t["s"])), 1)}
    extra = sorted({t["who"] for ts in turns.values() for t in ts} - set(label))
    grids = {n: _grid(ts, length) for n, ts in turns.items()}
    cards, i, size = [], 0, min(map(len, grids.values()))
    while i < size:
        now = [grids[n][i] for n in grids]
        # Only one voice each, and not the same: overlaps and silences are another matter.
        if all(len(x) == 1 for x in now) and len(set(now)) > 1:
            j = i
            while j < size and [grids[n][j] for n in grids] == now:
                j += 1
            if j - i >= 10:
                cards.append({"s": round(i / 10, 1), "e": round(j / 10, 1), "who": {n: next(iter(x)) for n, x in zip(grids, now)}})
            i = j
        else:
            i += 1
    luck = random.Random(folder.name)
    luck.shuffle(cards)
    cards = sorted(cards[:TURNS], key=lambda c: c["s"])
    for c in cards:
        c["id"] = _id(folder.name, "voice", c["s"], c["e"], *c["who"].values())
    samples = []
    for who in list(label) + extra:
        mine = [t for ts in turns.values() for t in ts if t["who"] == who]
        # The best sample is a long moment every model gives to this voice.
        best = max(mine, key=lambda t: (_agreed(grids, t), t["e"] - t["s"]))
        samples.append({"who": who, "label": label.get(who, f"Autre {who}"), "s": best["s"], "e": min(best["e"], best["s"] + 6)})
    return {"samples": samples, "cards": cards, "counts": {n: len({t["who"] for t in ts}) for n, ts in turns.items()}}


def _agreed(grids: dict, turn: dict) -> int:
    span = range(int(turn["s"] * 10), int(turn["e"] * 10))
    return sum(all(i < len(g) and g[i] == {turn["who"]} for g in grids.values()) for i in span)


# ---------- report ----------

def report(folders: list[Path], names: list[str], answers: dict) -> dict:
    """Counts only: no word of a call, so that it can be shared."""
    calls = []
    for n, folder in enumerate(folders, 1):
        engines = _words(folder)
        call = {"call": n, "engines": {}, "voices": {}, "failed": {}}
        for name in SPEECH + VOICES:
            data = _load(folder, name)
            if data is None:
                call["failed"][name] = "non lancé"
            elif "error" in data:
                call["failed"][name] = data["error"]
            else:
                call["voices" if name in VOICES else "engines"][name] = {k: data.get(k) for k in ("seconds", "memory_gb")}
        if PIVOT in engines and len(engines) > 1:
            items, total = disagreements(engines)
            call.update(words=total, disagreements=len(items), too_long=sum(map(too_long, items)),
                        repeats=sum(only_repeats(i) and not too_long(i) for i in items))
            cards = word_cards(folder, names)
            for kind in ("random", "important"):
                heard = [c for c in cards if c["kind"] == kind and answers.get(c["id"], {}).get("text") is not None]
                call[f"{kind}_heard"] = len(heard)
                for name in engines:
                    good = sum(_same(c["said"][name], answers[c["id"]]["text"]) for c in heard)
                    call["engines"][name][f"{kind}_right"] = good
            heard = [c for c in cards if answers.get(c["id"], {}).get("text") is not None]
            for name, words in engines.items():
                call["engines"][name]["words"] = len(words)
                doubt = _doubt(name, words, heard, answers)
                if doubt:
                    call["engines"][name]["doubt"] = doubt
            call["cohere_and_whisper"] = _second_ear(heard, answers)
        voices = voice_cards(folder)
        judged = [c for c in voices["cards"] if answers.get(c["id"], {}).get("who")]
        call["voices_heard"] = len(judged)
        for name in call["voices"]:
            call["voices"][name]["people"] = voices.get("counts", {}).get(name)
            call["voices"][name]["right"] = sum(c["who"].get(name) == answers[c["id"]]["who"] for c in judged)
        calls.append(call)
    return {"calls": calls, "names": len(names)}


def _doubt(name: str, words: list[dict], heard: list[dict], answers: dict) -> dict | None:
    """Does an engine hesitate where it is wrong? The words it is least sure of,
    one in ten, against the mistakes that were heard."""
    sure = sorted(w["p"] for w in words if w.get("p") is not None)
    if len(sure) < 50:
        return None
    limit = sure[len(sure) // 10]
    wrong = right = wrong_low = right_low = 0
    for c in heard:
        if not c["where"].get(name):
            continue
        a, b = c["where"][name]
        low = any(w.get("p") is not None and w["p"] < limit for w in words[a:b])
        if _same(c["said"][name], answers[c["id"]]["text"]):
            right, right_low = right + 1, right_low + low
        else:
            wrong, wrong_low = wrong + 1, wrong_low + low
    return {"wrong": wrong, "wrong_flagged": wrong_low, "right": right, "right_flagged": right_low}


def _second_ear(heard: list[dict], answers: dict) -> dict:
    """If Granite listened again after an engine: how often would it be right to speak up?"""
    out = {}
    for first in ("whisper", "cohere"):
        for second in ("granite", "granite_names"):
            both = [c for c in heard if first in c["said"] and second in c["said"] and not _same(c["said"][first], c["said"][second])]
            truth = lambda c: answers[c["id"]]["text"]
            out[f"{first}+{second}"] = {
                "cards": len(both),
                "second_right": sum(_same(c["said"][second], truth(c)) for c in both),
                "first_right": sum(_same(c["said"][first], truth(c)) for c in both),
            }
    return out
