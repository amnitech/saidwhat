"""The bench decides which model stays: its counting must be right."""
import json
import sys
import threading
import urllib.request
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "bench"))
import audio  # noqa: E402
import compare  # noqa: E402
import run_models  # noqa: E402
import second_report  # noqa: E402
import server  # noqa: E402


def words(text, timed=True, p=0.9):
    return [{"w": w, "s": i * 0.5 if timed else None, "e": i * 0.5 + 0.4 if timed else None, "p": p if timed else None}
            for i, w in enumerate(text.split())]


def call(folder: Path, turns=None, seconds=20, **engines):
    folder.mkdir(parents=True, exist_ok=True)
    with wave.open(str(folder / "audio.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000 * seconds)
    for name, text in engines.items():
        audio.write(folder, name, {"words": words(text, name != "granite"), "seconds": 1})
    for name, found in (turns or {}).items():
        audio.write(folder, name, {"turns": [{"s": s, "e": e, "who": who} for s, e, who in found]})
    return folder


def test_same_words_are_not_a_disagreement():
    found, total = compare.disagreements({"whisper": words("Euh, l’été, c'est fini."), "cohere": words("l'ete c'est fini")})
    assert found == [] and total == 5


def test_each_engine_keeps_its_own_words_at_the_same_place():
    found, _ = compare.disagreements({
        "whisper": words("on parle de Kwanta avec Marie demain"),
        "cohere": words("on parle de Quanta avec Marie demain"),
        "granite": words("on parle de Quanta avec la mairie demain", timed=False),
    })
    assert [c["said"] for c in found] == [
        {"whisper": "Kwanta", "cohere": "Quanta", "granite": "Quanta"},
        {"whisper": "Marie", "cohere": "Marie", "granite": "la mairie"},
    ]
    assert found[0]["before"] == "on parle de" and found[0]["s"] == 1.4 and found[0]["e"] == 2.0


@pytest.mark.parametrize("other, said", [
    ("je ne veux pas partir", {"whisper": "", "cohere": "ne"}),
    ("veux pas partir", {"whisper": "je", "cohere": ""}),
    ("je veux pas partir ce soir", {"whisper": "", "cohere": "ce soir"}),
])
def test_added_and_missing_words(other, said):
    found, _ = compare.disagreements({"whisper": words("je veux pas partir"), "cohere": words(other)})
    assert [c["said"] for c in found] == [said]


def test_an_empty_engine_is_one_big_disagreement():
    found, _ = compare.disagreements({"whisper": words("bonjour à tous"), "cohere": []})
    assert found[0]["said"] == {"whisper": "bonjour à tous", "cohere": ""}
    found, _ = compare.disagreements({"whisper": [], "cohere": words("bonjour")})
    assert found[0]["said"] == {"whisper": "", "cohere": "bonjour"}


def test_what_matters():
    card = lambda a, b, before="on a": {"said": {"whisper": a, "cohere": b}, "before": before}
    assert compare.matters(card("quinze", "15"), [])
    assert compare.matters(card("veux", "veux pas"), [])
    assert compare.matters(card("le Kwanta", "le quanta"), [])
    assert compare.matters(card("cloud", "claude"), ["Claude"])
    assert not compare.matters(card("les", "des"), ["Claude"])


def test_choices_hide_the_authors_and_repeat_nothing():
    card = {"id": "x", "said": {"whisper": "Kwanta", "cohere": "Quanta,", "granite": "quanta"}}
    assert sorted(compare.choices(card)) == ["Kwanta", "Quanta,"]
    assert compare.choices(card) == compare.choices(card)


def test_cards_are_the_same_each_time(tmp_path):
    a = " ".join(f"mot{i} commun" for i in range(200))
    b = " ".join(f"autre{i} commun" for i in range(200))
    folder = call(tmp_path / "c", whisper=a, cohere=b)
    cards = compare.word_cards(folder, [])
    assert cards == compare.word_cards(folder, [])
    assert sum(c["kind"] == "random" for c in cards) == compare.AT_RANDOM
    assert len({c["id"] for c in cards}) == len(cards) == compare.AT_RANDOM + compare.IMPORTANT


def test_the_report_counts_who_was_right_and_says_no_word(tmp_path):
    folder = call(tmp_path / "secret", whisper="on parle de Kwanta avec Marie demain", cohere="on parle de Quanta avec Marie demain",
                  granite="on parle de Quanta avec mairie demain")
    audio.write(folder, "granite_names", {"error": "OutOfMemoryError"})
    cards = compare.word_cards(folder, ["Quanta"])
    truth = {"Kwanta": "quanta", "Marie": "Marie"}
    known = {c["id"]: {"text": truth[c["said"]["whisper"]]} for c in cards}
    out = compare.report([folder], ["Quanta"], known)
    engines = out["calls"][0]["engines"]
    assert {n: e["random_right"] for n, e in engines.items()} == {"whisper": 1, "cohere": 2, "granite": 1}
    assert out["calls"][0]["failed"]["granite_names"] == "OutOfMemoryError"
    assert out["calls"][0]["cohere_and_whisper"]["whisper+granite"] == {"cards": 2, "second_right": 1, "first_right": 1}
    text = json.dumps(out).lower()
    assert not any(w in text for w in ("quanta", "kwanta", "marie", "secret"))


def test_skipped_cards_do_not_count(tmp_path):
    folder = call(tmp_path / "c", whisper="on va là", cohere="on va ici")
    known = {c["id"]: {"skip": True} for c in compare.word_cards(folder, [])}
    assert compare.report([folder], [], known)["calls"][0]["random_heard"] == 0


def test_doubt_sees_low_confidence_on_a_mistake():
    heard = [{"id": "a", "said": {"whisper": "faux"}, "where": {"whisper": [5, 6]}},
             {"id": "b", "said": {"whisper": "bon"}, "where": {"whisper": [60, 61]}}]
    mots = words(" ".join(["mot"] * 100))
    for i in range(10):
        mots[i]["p"] = 0.1
    out = compare._doubt("whisper", mots, heard, {"a": {"text": "vrai"}, "b": {"text": "bon"}})
    assert out == {"wrong": 1, "wrong_flagged": 1, "right": 1, "right_flagged": 0}


def test_voices_get_the_same_names_before_they_are_compared(tmp_path):
    folder = call(tmp_path / "c", turns={
        "voices_pyannote31": [(0, 6, "A"), (6, 12, "B"), (12, 18, "A")],
        "voices_community1": [(0, 6, "1"), (6, 18, "0")],
        "voices_nemotron": [(0, 6, "0"), (6, 12, "1"), (12, 18, "0")],
    })
    out = compare.voice_cards(folder)
    assert len(out["cards"]) == 1
    card = out["cards"][0]
    assert 12 <= card["s"] <= 12.2 and card["who"] == {"voices_pyannote31": "A", "voices_community1": "B", "voices_nemotron": "A"}
    assert [s["label"] for s in out["samples"]] == ["Voix 1", "Voix 2"]
    voices = compare.report([folder], [], {card["id"]: {"who": "A"}})["calls"][0]["voices"]
    assert {n: v["right"] for n, v in voices.items()} == {"voices_pyannote31": 1, "voices_community1": 0, "voices_nemotron": 1}


def test_a_voice_only_one_model_found_can_be_chosen(tmp_path):
    folder = call(tmp_path / "c", turns={"voices_pyannote31": [(0, 18, "A")], "voices_nemotron": [(0, 9, "0"), (9, 12, "1"), (12, 18, "0")]})
    out = compare.voice_cards(folder)
    assert [s["who"] for s in out["samples"]] == ["A", "+1"] and len(out["cards"]) == 1


def test_words_get_their_time_and_their_weakest_chance():
    class Tokens:
        all_special_ids = [0]

        def decode(self, ids):
            return "".join({1: "Bon", 2: "jour", 3: " Quan", 4: "ta,"}[i] for i in ids)
    sure = run_models.sure_words(Tokens(), [1, 2, 3, 4, 0], [0.9, 0.8, 0.3, 0.7, 1.0])
    assert sure == [("Bonjour", 0.8), ("Quanta,", 0.3)]
    assert run_models.join(sure, [{"text": "Quanta,", "timestamp": (1.0, 1.5)}], 10) == [
        {"w": "Bonjour", "s": None, "e": None, "p": 0.8}, {"w": "Quanta,", "s": 11.0, "e": 11.5, "p": 0.3}]


def test_a_model_that_fails_is_written_down_and_tried_again(tmp_path):
    def broken():
        raise RuntimeError("plus de mémoire")
    audio.attempt(tmp_path, "cohere", broken)
    assert "plus de mémoire" in json.loads((tmp_path / "cohere.json").read_text())["error"]


def test_the_page_saves_answers_and_does_not_name_the_engines(tmp_path, monkeypatch):
    call(tmp_path / "c.wav", whisper="on parle de Kwanta demain", cohere="on parle de Quanta demain")
    monkeypatch.setattr(server, "RESULTS", tmp_path)
    monkeypatch.setattr(server, "ANSWERS", tmp_path / "answers.json")
    monkeypatch.setattr(server, "terms", lambda: [])
    web = ThreadingHTTPServer(("127.0.0.1", 0), server.Page)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{web.server_port}"
    try:
        raw = urllib.request.urlopen(base + "/cards").read().decode()
        assert "whisper" not in raw and "cohere" not in raw
        card = json.loads(raw)[0]["words"][0]
        ask = urllib.request.Request(base + "/answer", json.dumps({"id": card["id"], "text": "Quanta"}).encode(), {"Content-Type": "application/json"})
        assert json.load(urllib.request.urlopen(ask)) == {"ok": True}
        assert json.load(urllib.request.urlopen(base + "/cards"))[0]["words"][0]["answer"] == {"text": "Quanta"}
        sound = urllib.request.urlopen(base + "/clip?call=0&s=1&e=3").read()
        assert sound[:4] == b"RIFF" and len(sound) == 44 + 2 * 32000
        assert json.load(urllib.request.urlopen(base + "/report"))["calls"][0]["engines"]["cohere"]["random_right"] == 1
    finally:
        web.shutdown()
        web.server_close()


def test_the_second_round_uses_the_answers_already_given(tmp_path):
    folder = call(tmp_path / "secret", whisper="on parle de Kwanta avec Marie et du prix demain", cohere="on parle de Quanta avec Marie et du prix demain",
                  granite="on parle de Quanta avec mairie et du prix demain")
    cards = compare.word_cards(folder, ["Quanta"])
    known = {c["id"]: {"text": {"Kwanta": "Quanta", "Marie": "Marie"}[c["said"]["whisper"]]} for c in cards}
    call(folder, whisper_names="on parle de Quanta avec Quanta et du prix ce soir")
    out = second_report.second_report([folder], ["Quanta"], known)
    row = out["engines"]["whisper_names"]
    assert (row["better"], row["worse"]) == (1, 1)
    assert out["calls"][0]["names_written"] == {"whisper": [0], "cohere": [1], "granite": [1], "whisper_names": [2]}
    assert out["calls"][0]["places_unlike_whisper"] == {"whisper_names": 3}
    agreed = out["signals_on_whisper"]["cohere et granite d'accord contre whisper"]
    assert agreed == {"wrong": 1, "wrong_flagged": 1, "right": 1, "right_flagged": 0, "all_flagged": 1}
    text = json.dumps(out).lower()
    assert not any(w in text for w in ("quanta", "kwanta", "marie", "secret"))


def test_a_hesitation_is_read_at_the_right_word(tmp_path):
    line = " ".join(f"mot{i}" for i in range(60))
    folder = call(tmp_path / "c", whisper=line, cohere=line.replace("mot30", "autre"))
    card = compare.word_cards(folder, [])[0]
    mots = words(line)
    for i in (1, 2, 3, 4, 5, 6):
        mots[i]["p"] = 0.2
    mots[30]["p"] = 0.1
    audio.write(folder, "faster", {"words": mots})
    out = second_report.second_report([folder], [], {card["id"]: {"text": "autre"}})
    assert out["signals_on_whisper"]["faster hésite"] == {"wrong": 1, "wrong_flagged": 1, "right": 0, "right_flagged": 0, "all_flagged": 1}


@pytest.mark.parametrize("a, b, expected", [(2, 3, (1, 3)), (1, 2, (1, 3)), (0, 1, (0, 1)), (4, 5, (3, 4))])
def test_a_place_inside_a_longer_change_takes_all_of_it(a, b, expected):
    first, second = (compare.pieces(words(t)) for t in ("un deux trois quatre cinq", "un x y cinq"))
    assert compare.there(compare.steps_between(first, second), len(second), a, b) == expected
