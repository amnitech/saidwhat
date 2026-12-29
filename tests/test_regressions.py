"""Failures found in the December 2026 audit. Each one happened for real."""
import asyncio
import json
import sys
import time
import types

import httpx
import pytest
from fastapi.testclient import TestClient

import app.analyzer as analyzer
import app.main as main_mod
from app import ollama_runner, openrouter_runner, transcriber
from app.config import get_config
from app.main import _load_jobs_from_disk, app, jobs
from tests.fakes import fake_transcriber


@pytest.fixture
def client(project, monkeypatch):
    monkeypatch.setattr(main_mod, "transcribe_file", fake_transcriber(project))
    jobs.clear()
    with TestClient(app) as c:
        yield c
    jobs.clear()


def settle(client, job_id, timeout=5.0):
    """Wait until nothing runs on the job, and return it."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("transcribed", "done", "error"):
            return job
        time.sleep(0.01)
    raise AssertionError(f"still {job['status']}")


def upload(client, name="meeting.mp3"):
    job_id = client.post("/api/upload", files={"file": (name, b"xx")}).json()["job_id"]
    settle(client, job_id)
    return job_id


def answers(monkeypatch, *parts, error=None):
    async def stream(**kw):
        for part in parts:
            yield part
        if error:
            raise RuntimeError(error)
    monkeypatch.setattr(analyzer, "stream_ollama", stream)


def analyze(client, job_id, pattern="summarize_meeting"):
    assert client.post(f"/api/jobs/{job_id}/analyze", json={"pattern": pattern}).status_code == 202
    return settle(client, job_id)


# --- other websites -------------------------------------------------------

@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://testserver.evil.example", "http://testserver:9"])
def test_other_origins_are_refused(client, origin):
    job_id = upload(client)
    for call in (client.get, client.delete):
        resp = call(f"/api/jobs/{job_id}", headers={"Origin": origin})
        assert resp.status_code == 403
        assert "access-control-allow-origin" not in resp.headers
    assert job_id in jobs


def test_same_origin_is_served(client):
    assert client.get("/api/jobs", headers={"Origin": "http://testserver"}).status_code == 200


def test_unknown_host_is_refused(client):
    """DNS rebinding: an attacker's domain pointed at 127.0.0.1."""
    assert client.get("/api/jobs", headers={"Host": "evil.example"}).status_code == 403


@pytest.mark.parametrize("name", ["../profiles", "..", "", "a/b", "/etc"])
def test_pattern_and_profile_names_stay_in_their_folder(project, name):
    for find in (analyzer.find_pattern, analyzer.find_profile):
        with pytest.raises(FileNotFoundError):
            find(name, get_config())


# --- a failed analysis ----------------------------------------------------

def test_failed_analysis_keeps_the_recording_usable(client, monkeypatch):
    job_id = upload(client)
    answers(monkeypatch, error="Ollama is off")
    job = analyze(client, job_id)
    assert job["status"] == "transcribed"
    assert (job["analyses"][-1]["status"], job["analyses"][-1]["error"]) == ("error", "Ollama is off")
    assert client.patch(f"/api/jobs/{job_id}/speakers", json={"SPEAKER_00": "Alice"}).status_code == 200
    answers(monkeypatch, "Good answer")
    job = analyze(client, job_id)
    assert (job["status"], job["analyses"][-1]["content"]) == ("done", "Good answer")


def test_partial_answer_is_kept_and_marked(client, monkeypatch):
    job_id = upload(client)
    answers(monkeypatch, "Half an ans", error="provider died")
    analyze(client, job_id)
    jobs.clear()
    _load_jobs_from_disk()
    stored = client.get(f"/api/jobs/{job_id}").json()["analyses"][-1]
    assert (stored["status"], stored["content"], stored["error"]) == ("incomplete", "Half an ans", "provider died")


def test_missing_transcript_does_not_hang(client):
    job_id = upload(client)
    jobs[job_id].transcript_path = "/nowhere/transcript.txt"
    assert analyze(client, job_id)["analyses"][-1]["status"] == "error"


def test_second_analysis_is_refused_while_one_runs(client, monkeypatch):
    job_id = upload(client)

    async def slow(**kw):
        await asyncio.sleep(0.2)
        yield "x"
    monkeypatch.setattr(analyzer, "stream_ollama", slow)
    codes = [client.post(f"/api/jobs/{job_id}/analyze", json={"pattern": "summarize_meeting"}).status_code for _ in range(2)]
    assert codes == [202, 400]
    settle(client, job_id)


# --- history --------------------------------------------------------------

def test_history_survives_a_restart_in_order_with_its_names(client, monkeypatch):
    job_id = upload(client)
    for text in ("first", "second"):
        answers(monkeypatch, text)
        analyze(client, job_id)
        time.sleep(1.05)  # file names sort by second
    jobs.clear()
    _load_jobs_from_disk()
    job = client.get(f"/api/jobs/{job_id}").json()
    assert [a["content"] for a in job["analyses"]] == ["first", "second"]
    listed = client.get(f"/api/jobs/{job_id}/analyses").json()
    assert {(a["pattern"], a["profile"]) for a in listed} == {("summarize_meeting", "default")}


def test_names_of_older_files_are_recovered():
    parsed = main_mod._parse_analysis_filename("2026-03-07T10-21-19_user_pain_extraction_exemple-fondateur")
    assert (parsed["pattern"], parsed["profile"]) == ("user_pain_extraction", "exemple-fondateur")
    assert parsed["timestamp"] == "2026-03-07 10:21:19"


def test_deleting_the_last_analysis(client, monkeypatch, project):
    job_id = upload(client)
    answers(monkeypatch, "x")
    analysis_id = analyze(client, job_id)["analyses"][0]["id"]
    assert client.delete(f"/api/jobs/{job_id}/analyses/{analysis_id}").status_code == 200
    job = client.get(f"/api/jobs/{job_id}").json()
    assert (job["status"], job["analyses"]) == ("transcribed", [])
    assert list((project / "output/jobs" / job_id / "analyses").iterdir()) == []


# --- deletion -------------------------------------------------------------

@pytest.mark.parametrize("audio", [True, False])
def test_delete_erases_what_was_asked(client, project, audio):
    job_id = upload(client, "private.mp3")
    client.delete(f"/api/jobs/{job_id}?delete_files=true&delete_audio={audio}")
    assert not (project / "output/jobs" / job_id).exists()
    assert bool(list((project / "input").rglob("private.mp3"))) is not audio


def test_delete_while_running_leaves_nothing(client, project):
    job_id = client.post("/api/upload", files={"file": ("slow-private.mp3", b"xx")}).json()["job_id"]
    time.sleep(0.1)
    client.delete(f"/api/jobs/{job_id}?delete_files=true&delete_audio=true")
    time.sleep(1.8)
    assert not (project / "output/jobs" / job_id).exists()
    assert not list((project / "input").rglob("slow-private.mp3"))


def test_delete_reports_files_still_on_disk(client, monkeypatch):
    job_id = upload(client)
    monkeypatch.setattr(main_mod.shutil, "rmtree", lambda *a, **k: None)
    body = client.delete(f"/api/jobs/{job_id}?delete_files=true").json()
    assert body["deleted"] is False and body["failed"]


# --- providers ------------------------------------------------------------

def use(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


async def read(stream):
    return "".join([part async for part in stream])


def sse(*events):
    return "".join(f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n" for e in events)


TEXT = {"choices": [{"delta": {"content": "half"}}]}


@pytest.mark.parametrize("body", [
    sse(TEXT, {"error": {"message": "died"}, "choices": [{"delta": {}, "finish_reason": "error"}]}),
    sse(TEXT),
    sse(TEXT, {"choices": [{"delta": {}, "finish_reason": "length"}]}, "[DONE]"),
    sse("[DONE]"),
])
def test_openrouter_never_passes_a_cut_answer(monkeypatch, body):
    use(monkeypatch, lambda req: httpx.Response(200, text=body))
    with pytest.raises(RuntimeError):
        asyncio.run(read(openrouter_runner.stream_openrouter("t", "s", api_key="k")))


def test_openrouter_full_answer(monkeypatch):
    use(monkeypatch, lambda req: httpx.Response(200, text=sse(TEXT, {"choices": [{"delta": {}, "finish_reason": "stop"}]}, "[DONE]")))
    assert asyncio.run(read(openrouter_runner.stream_openrouter("t", "s", api_key="k"))) == "half"


@pytest.mark.parametrize("lines", [
    ['{"response":"half"}'], ['{"response":"half"}', '{"error":"died"}'],
    ['{"response":"half","done":true,"done_reason":"length"}'], ['{"response":"","done":true}'],
])
def test_ollama_never_passes_a_cut_answer(monkeypatch, lines):
    use(monkeypatch, lambda req: httpx.Response(200, text="\n".join(lines)))
    with pytest.raises(RuntimeError):
        asyncio.run(read(ollama_runner.stream_ollama("t", "s")))


def test_slow_openrouter_falls_back_and_says_so(client, monkeypatch):
    async def times_out(**kw):
        raise RuntimeError("OpenRouter n'a pas répondu à temps.")
        yield
    monkeypatch.setattr(analyzer, "stream_openrouter", times_out)
    job_id = upload(client)
    answers(monkeypatch, "from ollama")
    last = analyze(client, job_id, "user_pain_extraction")["analyses"][-1]
    assert (last["status"], last["content"]) == ("done", "from ollama")
    assert "OpenRouter" in last["note"]


def test_a_timeout_is_an_error_the_fallback_understands(monkeypatch):
    def slow(req):
        raise httpx.ReadTimeout("slow")
    use(monkeypatch, slow)
    with pytest.raises(RuntimeError, match="à temps"):
        asyncio.run(read(openrouter_runner.stream_openrouter("t", "s", api_key="k")))


def test_two_providers_are_never_glued(client, monkeypatch):
    async def dies(**kw):
        yield "half of A"
        raise RuntimeError("cut")
    monkeypatch.setattr(analyzer, "stream_openrouter", dies)
    job_id = upload(client)
    answers(monkeypatch, "all of B")
    last = analyze(client, job_id, "user_pain_extraction")["analyses"][-1]
    assert (last["status"], last["content"]) == ("incomplete", "half of A")


# --- speakers -------------------------------------------------------------

def test_missing_speakers_are_explained(monkeypatch, project):
    """Runs the real pipeline on a fake whisperx, without a Hugging Face token."""
    fake = types.ModuleType("whisperx")
    segment = {"start": 0.0, "end": 1.0, "text": " Bonjour"}
    model = types.SimpleNamespace(transcribe=lambda *a, **k: {"segments": [segment], "language": "fr"})
    fake.load_model = lambda *a, **k: model
    fake.load_audio = lambda path: [0.0]
    fake.load_align_model = lambda **k: (None, None)
    fake.align = lambda segs, *a, **k: {"segments": segs, "language": "fr"}
    monkeypatch.setitem(sys.modules, "whisperx", fake)
    monkeypatch.setattr(transcriber, "_whisper_model", None)
    monkeypatch.setattr(transcriber, "_diarization_pipeline", None)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    meta = transcriber._transcribe_sync(project / "a.wav", get_config(), diarize=True, job_id="j", language="fr")
    assert meta["segments"][0]["text"] == "Bonjour"
    assert "Hugging Face" in meta["warnings"][0]
