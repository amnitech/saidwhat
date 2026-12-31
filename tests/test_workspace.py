"""Review, vocabulary, report: what a person decides, and what never happens without them."""
import json
import re
import shutil
import time

import pytest
from fastapi.testclient import TestClient

import app.analyzer as analyzer
import app.main as main_mod
from app import brief, review, vocabulary, workspace
from app.main import _load_jobs_from_disk, app, jobs
from app import words as words_mod
from app.words import find_doubts, find_strangers
from tests import phrases
from tests.fakes import fake_transcriber
from tests.test_regressions import client, settle, upload  # noqa: F401

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No model anywhere, and any online call is a failure of the test."""
    async def nothing():
        return None

    async def forbidden(**kw):
        raise AssertionError("text sent online")
        yield
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(workspace, "installed_models", nothing)
    monkeypatch.setattr(analyzer, "stream_openrouter", forbidden)


def model(monkeypatch, *answers, name="stream_ollama"):
    """A model that gives these answers in turn. Returns what it was asked."""
    asked, left = [], list(answers)

    async def models():
        return ["magistral:latest"]

    async def stream(**kw):
        asked.append(kw)
        yield left.pop(0)
    monkeypatch.setattr(workspace, "installed_models", models)
    monkeypatch.setattr(analyzer, name, stream)
    return asked


@pytest.fixture
def demo(client):  # noqa: F811
    assert client.post("/api/demo").json()["id"] == "demo00000000"
    return client


URL = "/api/jobs/demo00000000"


def see(c):
    return c.get(f"{URL}/review").json()


def accept(c, doubts, rev):
    changes = {}
    for d in doubts:
        changes[d["first"]] = d["text"]
        changes.update({i: "" for i in range(d["first"] + 1, d["last"] + 1)})
    return c.post(f"{URL}/review", json={"rev": rev, "op": "commit", "entry": {"ids": [d["id"] for d in doubts], "changes": changes}})


def report(c, **order):
    r = c.post(f"{URL}/report", json={"provider": "ollama", **order})
    assert r.status_code == 202, r.text
    for _ in range(300):
        if not (v := see(c))["report_job"]["running"]:
            return v
        time.sleep(0.01)
    raise AssertionError("never finished")


# --- finding doubts ---

def doubts(text, *terms, skip=()):
    entries = [{"term": t, "heard": [], "refused": {}} if isinstance(t, str) else t for t in terms]
    return [(d["heard"], d["text"], d["why"]) for d in find_doubts(text.split(), {0}, entries, set(skip))]


@pytest.mark.parametrize("text, term, expected", [
    ("on paye l'ursaf, demain", "Urssaf", "l'Urssaf,"),
    ("le compte quonto est", "Qonto", "Qonto"),
    ("avec Maël Carré.", "Maëlle Quéré", "Maëlle Quéré."),
    ("voir Yannick lundi", "Yannig", "Yannig"),
])
def test_names_written_by_ear_are_found(text, term, expected):
    assert [d[1] for d in doubts(text, term)] == [expected]


@pytest.mark.parametrize("text, term", [
    ("il ne faut pas", "Pas"), ("c'est non", "Nom"), ("en 2026 oui", "Deux"),
    ("le compte Qonto est bon", "Qonto"), ("un pain pour demain", "Pin"),
])
def test_common_words_are_left_alone(text, term):
    assert doubts(text, term) == []


def test_a_proposal_never_crosses_a_sentence_or_a_settled_word():
    term = {"term": "Levéo", "heard": ["le vélo"], "refused": {}}
    assert doubts("prends le vélo", term) == [("le vélo", "Levéo", "known")]
    assert doubts("prends le, vélo", term) == []
    assert doubts("prends le vélo", term, skip={2}) == []


# --- the journal ---

def test_corrections_are_undone_redone_and_exported(demo):
    first = see(demo)
    assert [d["heard"] for d in first["doubts"]].count("le vélo") == 3
    raw = (review_folder() / "transcript.json").read_bytes()
    same = [d for d in first["doubts"] if d["heard"] == "le vélo"]
    after = accept(demo, same, first["rev"]).json()
    assert len(after["doubts"]) == len(first["doubts"]) - 3
    text = demo.get(f"{URL}/download/txt").text
    assert text.count("Levéo") == 3 and "le vélo" not in text
    assert "Levéo" in demo.get(f"{URL}/download/srt").text
    undone = demo.post(f"{URL}/review", json={"rev": after["rev"], "op": "undo"}).json()
    assert len(undone["doubts"]) == len(first["doubts"]) and undone["redo"] == 1
    assert "Levéo" not in demo.get(f"{URL}/download/txt").text
    redone = demo.post(f"{URL}/review", json={"rev": undone["rev"], "op": "redo"}).json()
    assert len(redone["doubts"]) == len(after["doubts"])
    assert (review_folder() / "transcript.json").read_bytes() == raw


def review_folder():
    return workspace.folder_of("demo00000000")


def test_two_windows_cannot_overwrite_each_other(demo):
    v = see(demo)
    assert accept(demo, v["doubts"][:1], v["rev"]).status_code == 200
    assert accept(demo, v["doubts"][1:2], v["rev"]).status_code == 409
    assert len(see(demo)["entries"]) == 1


@pytest.mark.parametrize("entry", [
    {}, {"changes": {"999999": "x"}}, {"changes": {"-1": "x"}}, {"changes": {"1": 5}},
    {"voices": {"0": "Nobody"}}, {"voices": {"9999": "SPEAKER_00"}}, {"ids": ["x"]}, {"ids": ["1-99999-x"]},
])
def test_impossible_corrections_are_refused(demo, entry):
    rev = see(demo)["rev"]
    assert demo.post(f"{URL}/review", json={"rev": rev, "op": "commit", "entry": entry}).status_code == 400
    assert see(demo)["rev"] == rev


def test_a_pair_refused_twice_is_silent_everywhere_until_restored(client):  # noqa: F811
    client.post("/api/vocabularies/general/terms", json={"op": "learn", "term": "Meetings"})
    ids = [upload(client, f"{n}-meeting.mp3") for n in "abc"]
    # The engine wrote « Words of a-meeting.mp3 »: teach what it means.
    client.post("/api/vocabularies/general/terms", json={"op": "learn", "term": "Swords", "heard": "Words"})
    seen = {}
    for i in ids:
        v = client.get(f"/api/jobs/{i}/review").json()
        seen[i] = [d["suggest"] for d in v["doubts"]]
        for d in v["doubts"][:1]:
            v = client.post(f"/api/jobs/{i}/review", json={"rev": v["rev"], "op": "commit", "entry": {
                "ids": [d["id"]], "refused": [[d["heard"], d["suggest"]]]}}).json()
            assert v["doubts"] == []
    assert [len(s) for s in seen.values()] == [1, 1, 0]
    client.post("/api/vocabularies/general/terms", json={"op": "unmute", "term": "Swords", "heard": "words"})
    assert len(client.get(f"/api/jobs/{ids[2]}/review").json()["doubts"]) == 1


def test_undoing_a_refusal_takes_it_back(demo):
    v = see(demo)
    d = v["doubts"][0]
    v = demo.post(f"{URL}/review", json={"rev": v["rev"], "op": "commit", "entry": {"ids": [d["id"]], "refused": [[d["heard"], d["suggest"]]]}}).json()
    refused = lambda: [t["refused"] for t in demo.get("/api/vocabularies/boulangerie-exemple").json()["terms"] if t["refused"]]  # noqa: E731
    assert refused()
    demo.post(f"{URL}/review", json={"rev": v["rev"], "op": "undo"})
    assert not refused()


def test_a_passage_can_change_voice(demo):
    v = see(demo)
    other = next(k for k in v["speakers"] if k != v["segments"][0]["speaker"])
    demo.post(f"{URL}/review", json={"rev": v["rev"], "op": "commit", "entry": {"voices": {"0": other}}})
    assert demo.get(f"{URL}/download/txt").text.startswith(f"[{v['speakers'][other]}]")


def test_corrections_survive_a_restart(demo):
    v = see(demo)
    accept(demo, v["doubts"][:1], v["rev"])
    demo.patch(f"{URL}/title", json={"title": "Mon titre"})
    jobs.clear()
    _load_jobs_from_disk()
    after = see(demo)
    assert after["title"] == "Mon titre" and len(after["entries"]) == 1
    item = demo.get("/api/library").json()[0]
    assert (item["title"], item["to_check"], item["decisions"]) == ("Mon titre", len(v["doubts"]) - 1, 1)


def test_deleting_the_vocabulary_of_a_text_leaves_it_readable(demo):
    demo.delete("/api/vocabularies/boulangerie-exemple")
    assert see(demo)["vocabulary"] == "general"


def test_naming_a_voice_is_a_decision_like_the_others(demo):
    raw = (review_folder() / "transcript.json").read_bytes()
    v = see(demo)
    label = next(iter(v["speakers"]))
    v = demo.post(f"{URL}/review", json={"rev": v["rev"], "op": "commit", "entry": {"names": {label: "Zoé"}}}).json()
    assert v["speakers"][label] == "Zoé" and "[Zoé]" in demo.get(f"{URL}/download/txt").text
    assert demo.get(f"{URL}/download/json").json()["speakers"][label] == "Zoé"
    jobs.clear()
    _load_jobs_from_disk()
    assert see(demo)["speakers"][label] == "Zoé"
    v = demo.post(f"{URL}/review", json={"rev": v["rev"], "op": "undo"}).json()
    assert v["speakers"][label] != "Zoé" and "[Zoé]" not in demo.get(f"{URL}/download/srt").text
    assert (review_folder() / "transcript.json").read_bytes() == raw


def test_an_export_missed_by_a_stop_is_made_again(demo):
    v = see(demo)
    review.commit("demo00000000", review_folder(), v["rev"], "commit", {"changes": {"0": "Bonjour"}})
    assert "Bonjour" in demo.get(f"{URL}/download/txt").text


def test_undoing_a_refusal_acts_on_the_vocabulary_it_was_made_in(demo):
    v = see(demo)
    d = v["doubts"][0]
    demo.post(f"{URL}/review", json={"rev": v["rev"], "op": "commit", "entry": {"ids": [d["id"]], "refused": [[d["heard"], d["suggest"]]]}})
    v = demo.patch(f"{URL}/vocabulary", json={"vocabulary": "general"}).json()
    demo.post(f"{URL}/review", json={"rev": v["rev"], "op": "undo"})
    assert not any(t["refused"] for t in vocabulary.load("boulangerie-exemple")["terms"])


def test_a_late_save_never_brings_a_deleted_recording_back(demo):
    job = jobs["demo00000000"]
    v = see(demo)
    d = v["doubts"][0]
    demo.post(f"{URL}/review", json={"rev": v["rev"], "op": "commit", "entry": {"ids": [d["id"]], "refused": [[d["heard"], d["suggest"]]]}})
    demo.delete(f"{URL}?delete_files=true&delete_audio=true")
    assert not any(t["refused"] for t in vocabulary.load("boulangerie-exemple")["terms"])
    with pytest.raises(workspace.HTTPException):
        with workspace.editing(job):
            pass
    workspace.keep_title(job.id, "Late")
    if shutil.which("ffmpeg"):
        with pytest.raises(workspace.HTTPException):
            workspace._make_sound(job)
    assert not review_folder().exists()


# --- vocabulary ---

def test_a_glossary_table_is_imported_as_written(client):  # noqa: F811
    text = "| Entendu | Signifie |\n|---|---|\n| conto, quanto | **Qonto** |\n| Karpati (nom) | Karpathy |\ncloud -> Claude\nle vélo;Levéo\nMaëlle Quéré\n"
    r = client.post("/api/vocabularies/general/terms", json={"op": "import", "text": text}).json()
    assert {t["term"]: t["heard"] for t in r["terms"]} == {
        "Qonto": ["conto", "quanto"], "Karpathy": ["Karpati"], "Claude": ["cloud"], "Levéo": ["le vélo"], "Maëlle Quéré": []}
    assert r["added"] == 5
    assert client.post("/api/vocabularies/general/terms", json={"op": "import", "text": text}).json()["added"] == 0


def test_vocabulary_names_never_become_paths(client):  # noqa: F811
    made = client.post("/api/vocabularies", json={"name": "../../Été & Co"}).json()
    assert re.fullmatch(r"[a-z0-9-]+", made["id"])
    assert client.post("/api/vocabularies", json={"name": "../../été & co"}).status_code == 400
    assert client.get("/api/vocabularies/..%2f..%2fconfig").status_code == 404
    assert client.delete("/api/vocabularies/general").status_code == 400


def test_names_given_before_transcribing_are_learnt(client):  # noqa: F811
    r = client.post("/api/upload", data={"names": "Qonto, Maëlle Quéré"}, files={"file": ("a.mp3", b"xx")})
    settle(client, r.json()["job_id"])
    assert [t["term"] for t in client.get("/api/vocabularies/general").json()["terms"]] == ["Qonto", "Maëlle Quéré"]


# --- report ---

GOOD = {"title": "Léa, les baguettes", "summary": [{"text": "Un essai", "evidence": [1]}],
        "decisions": [{"text": "On commence lundi", "evidence": [2]}, {"text": "Sans preuve", "evidence": [9999]}],
        "actions": [{"text": "Envoyer", "who": "Léa", "when": "null", "evidence": ["3"]}], "questions": []}
CHECK = {"checks": [{"n": 1, "supported": "yes"}, {"n": 2, "supported": "no", "why": "Une idée"}, {"n": 3, "supported": "yes"}]}


def test_every_line_of_a_report_has_its_evidence(demo, monkeypatch):
    asked = model(monkeypatch, "sorry, no JSON", "<think>{}</think>```json\n" + json.dumps(GOOD) + "\n```", json.dumps(CHECK))
    r = report(demo)["report"]
    assert [i["text"] for i in r["summary"]] == ["Un essai"] and r["decisions"] == []
    assert [(i["text"], i["why"]) for i in r["unsure"]] == [("On commence lundi", "Une idée")]
    assert r["actions"][0]["who"] == "Léa" and r["actions"][0]["when"] is None
    assert r["dropped"] == 1 and r["verified"] and not r["outdated"]
    assert len(asked) == 3 and all(a["context"] == brief.LOCAL_CONTEXT for a in asked)
    assert "[00:" in demo.get(f"{URL}/markdown").text


def test_a_correction_makes_the_report_outdated(demo, monkeypatch):
    model(monkeypatch, json.dumps(GOOD), json.dumps(CHECK))
    v = report(demo)
    assert accept(demo, v["doubts"][:1], v["rev"]).json()["report"]["outdated"]


def test_a_failed_report_keeps_the_previous_one(demo, monkeypatch):
    before = see(demo)["report"]["summary"]
    model(monkeypatch, "no", "no")
    v = report(demo)
    assert "lisible" in v["report_job"]["error"] and v["report"]["summary"] == before


def test_a_missing_verdict_is_not_a_yes(demo, monkeypatch):
    one = {"summary": [{"text": "Un essai", "evidence": [1]}]}
    model(monkeypatch, json.dumps(one), json.dumps({"checks": [{"n": 2, "supported": "no"}]}))
    assert report(demo)["report"]["verified"] is False


def test_an_ollama_on_another_machine_is_not_called_local(demo, monkeypatch):
    asked = model(monkeypatch)
    monkeypatch.setitem(workspace.get_config().ai["ollama"], "url", "http://gpu.example.lan:11434")
    assert demo.get("/api/settings").json()["ollama"]["local"] is False
    upload(demo, "secret.mp3")
    time.sleep(0.3)
    assert asked == []  # no title asked from there without an agreement


def test_a_question_without_answer_says_so(demo, monkeypatch):
    model(monkeypatch, json.dumps({"found": True, "answer": "Peut-être", "evidence": []}))
    assert report(demo, question="Le prix ?")["questions"][0]["found"] is False


def test_nothing_goes_online_without_being_asked(demo, monkeypatch):
    """A key is configured and Ollama is off: still nothing leaves."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    assert demo.post(f"{URL}/report", json={"provider": "ollama"}).status_code == 409
    assert demo.post(f"{URL}/report", json={}).status_code == 422
    settle(demo, upload(demo, "secret.mp3"))
    s = demo.get("/api/settings").json()
    assert s["provider"] == "ollama" and s["online_titles"] is False


def test_a_title_written_by_a_person_is_never_replaced(demo, monkeypatch):
    demo.patch(f"{URL}/title", json={"title": "À moi"})
    model(monkeypatch, json.dumps(GOOD), json.dumps(CHECK))
    assert report(demo)["title"] == "À moi"


# --- life of a recording ---

def test_a_recording_interrupted_by_a_stop_is_resumed(project, monkeypatch):
    monkeypatch.setattr(main_mod, "transcribe_file", fake_transcriber(project))
    jobs.clear()
    with TestClient(app) as c:
        job_id = upload(c)
    folder = project / "output/jobs" / job_id
    (folder / "transcript.json").unlink()
    saved = json.loads((folder / "job.json").read_text())
    (folder / "job.json").write_text(json.dumps({**saved, "status": "transcribing", "attempts": 1}))
    (folder / "transcript.json").write_text('{"segments": [')  # cut while being written
    jobs.clear()
    with TestClient(app) as c:
        assert settle(c, job_id)["status"] == "transcribed"
    (folder / "transcript.json").unlink()
    (folder / "job.json").write_text(json.dumps({**saved, "status": "transcribing", "attempts": 2}))
    jobs.clear()
    with TestClient(app) as c:  # it stopped the server twice: not a third time
        assert settle(c, job_id)["status"] == "error"
    jobs.clear()


def test_a_failed_transcription_can_be_run_again(client, project, monkeypatch):  # noqa: F811
    job_id = upload(client, "broken.mp3")
    assert client.get(f"/api/jobs/{job_id}/review").status_code == 409

    async def cured(path, *args, **kw):
        return await fake_transcriber(project)("cured.mp3", *args, **kw)
    monkeypatch.setattr(main_mod, "transcribe_file", cured)
    assert client.post(f"/api/jobs/{job_id}/retry").status_code == 202
    assert settle(client, job_id)["status"] == "transcribed"
    assert client.post(f"/api/jobs/{job_id}/retry").status_code == 409


@needs_ffmpeg
def test_the_sound_can_be_sought(demo):
    shape = demo.get(f"{URL}/sound").json()
    assert shape["duration"] == pytest.approx(130, abs=3) and max(shape["peaks"]) == 1
    part = demo.get(f"{URL}/audio", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and len(part.content) == 100


def test_deleting_leaves_nothing_of_a_recording(demo):
    folder = review_folder()
    demo.get(f"{URL}/sound")
    done = demo.delete(f"{URL}?delete_files=true&delete_audio=true").json()
    assert done["failed"] == [] and not folder.exists()
    assert (workspace.DEMO_DIR / "conversation.mp3").exists()
    assert demo.post("/api/demo").status_code == 200  # and the example opens again


# --- the screen ---

def test_every_sentence_has_its_english():
    english = (phrases.APP / "static/en.js").read_text("utf-8")
    known = set(re.findall(r'^  "((?:[^"\\]|\\.)*)": "', english, re.M))
    ignored = {"EN", "FR", "DOMContentLoaded", "NotAllowedError", "NotFoundError"}
    assert phrases.on_screen() - known - ignored == set()
    said = {s for s in phrases.from_server() if s.startswith(("Ollama", "OpenRouter", "Le ", "Aucun", "Une "))}
    said -= {"Le champ 'name' est requis.", "Le projet ou la mission portée (peut rester vide)"}  # API of the profiles only
    assert {s for s in said if not any(s.startswith(k) for k in known)} == set()


def test_the_screen_is_never_older_than_the_server(client):  # noqa: F811
    for path in ("/", "/static/app.js"):
        assert client.get(path).headers["cache-control"] == "no-cache"


# --- names and unknown words ---

def strangers(*sentences, skip=(), known=(), language="fr"):
    words, breaks = [], set()
    for s in sentences:
        breaks.add(len(words))
        words += s.split()
    return find_strangers(words, breaks, set(skip), set(known), language)


@pytest.mark.parametrize("text, expected", [
    ("On parle de Kwanta demain", ["Kwanta"]),
    ("Bonjour. Hayet Bandou nous attend", ["Hayet Bandou"]),
    ("on a mergé hier avec l'Urssaf", ["mergé", "Urssaf"]),
    ("Peut-être que Marie et Pierre partent à Paris", []),
    ("Repartent-ils ? Ressaisir la farine, est-ce utile", []),
    ("Ouaiiis, euh, GPT4 et 15h30", []),
])
def test_only_unknown_words_and_names_are_asked_about(text, expected):
    assert [e["text"] for e in strangers(text)] == expected


def test_one_question_for_every_place_and_near_writings_together():
    found = strangers("on parle de Kwanta, puis de Runbot", "Kwanta avance", "et Quanta aussi")
    assert [(e["text"], len(e["places"]), e["like"]) for e in found] == [("Kwanta", 2, ["Quanta"]), ("Quanta", 1, ["Kwanta"]), ("Runbot", 1, [])]
    assert found[0]["places"][0] == {"first": 3, "last": 3, "before": "", "after": ","}


def test_a_name_never_crosses_a_sentence_and_known_words_are_silent():
    assert [e["text"] for e in strangers("avec Hayet, Bandou et moi")] == ["Hayet", "Bandou"]
    assert [e["text"] for e in strangers("avec Hayet", "Bandou parle")] == ["Hayet", "Bandou"]
    assert strangers("avec Runbot", known=["runbot"]) == [] and strangers("avec Runbot", skip=[1]) == []


def test_a_language_without_a_word_list_asks_nothing():
    assert strangers("wir sprechen", language="xx") == []


def test_confirming_settles_and_correcting_changes_every_place(demo):
    [lea] = see(demo)["strangers"]
    assert lea["text"] == "Léa" and len(lea["places"]) == 2
    ids = [f"{p['first']}-{p['last']}-ok" for p in lea["places"]]
    changes = {p["first"]: p["before"] + "Leïa" + p["after"] for p in lea["places"]}
    for changed in (changes, {}):  # corrected, then simply confirmed
        now = demo.post(f"{URL}/review", json={"rev": see(demo)["rev"], "op": "commit", "entry": {"ids": ids, "changes": changed}}).json()
        assert now["strangers"] == []
        back = demo.post(f"{URL}/review", json={"rev": now["rev"], "op": "undo"}).json()
        assert len(back["strangers"]) == 1
    demo.post(f"/api/vocabularies/{back['vocabulary']}/terms", json={"op": "learn", "term": "Léa"})
    assert see(demo)["strangers"] == []


def test_the_screen_knows_when_unknown_words_were_not_looked_for(demo, monkeypatch):
    assert see(demo)["strangers_sought"] is True
    monkeypatch.setattr("app.words.zipf_frequency", None)
    words_mod._frequency.cache_clear()
    review.forget("demo00000000")
    now = see(demo)
    words_mod._frequency.cache_clear()
    assert now["strangers_sought"] is False and now["strangers"] == []
