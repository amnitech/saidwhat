"""A recorded call: the computer on one track, the microphone on the other."""
import json
import shutil
import subprocess
import types
from pathlib import Path

import pytest

from app import transcriber
from app.config import get_config
from app.main import _load_jobs_from_disk, jobs
from tests.test_regressions import client, settle  # noqa: F401


def seg(start, end, text):
    return types.SimpleNamespace(start=start, end=end, text=text)


@pytest.fixture
def engine(monkeypatch, project):
    """faster-whisper path, with a scripted answer for each track."""
    said = {}

    def transcribe(path, **kw):
        answer = said[Path(path).stem]
        if isinstance(answer, Exception):
            raise answer
        return iter(answer), types.SimpleNamespace(duration=20.0, language="fr", language_probability=1.0)
    monkeypatch.setattr(transcriber, "_use_whisperx", False)
    monkeypatch.setattr(transcriber, "_get_model", lambda config: types.SimpleNamespace(transcribe=transcribe))

    def run():
        return transcriber._transcribe_sync(project / "call.wav", get_config(), job_id="j", language="fr",
                                            mic_path=project / "_micro.wav")
    return types.SimpleNamespace(said=said, run=run, folder=project / "output" / "jobs" / "j")


def test_tracks_are_interleaved_and_named(engine):
    engine.said.update(call=[seg(0, 2, "Bonjour Pierre"), seg(6, 8, "Très bien")], _micro=[seg(3, 5, "Salut, ça va ?")])
    meta = engine.run()
    assert (engine.folder / "transcript.txt").read_text() == "[Autres] Bonjour Pierre\n[Moi] Salut, ça va ?\n[Autres] Très bien\n"
    assert set(meta["speakers"]) == {"Moi", "Autres"}
    assert [s["id"] for s in json.loads((engine.folder / "transcript.json").read_text())["segments"]] == [1, 2, 3]


def test_echo_without_a_headset_is_written_once_and_reported(engine):
    engine.said.update(call=[seg(0, 4, "On commence lundi avec les baguettes.")],
                       _micro=[seg(0.2, 4, "on commence lundi avec les baguettes"), seg(4.5, 6, "D'accord, lundi me va.")])
    meta = engine.run()
    assert [(s["speaker"], s["text"]) for s in meta["segments"]] == [
        ("Autres", "On commence lundi avec les baguettes."), ("Moi", "D'accord, lundi me va.")]
    assert any("casque" in w for w in meta["warnings"])


@pytest.mark.parametrize("answer", ["On signe pas le contrat lundi", "On signe le contrat lundi 12", "Non on signe le contrat lundi"])
def test_an_answer_with_the_same_words_is_never_erased(engine, answer):
    engine.said.update(call=[seg(0, 3, "On signe le contrat lundi ?")], _micro=[seg(0.3, 3.2, answer)])
    assert [s["speaker"] for s in engine.run()["segments"]] == ["Autres", "Moi"]


def test_same_words_later_are_not_an_echo(engine):
    engine.said.update(call=[seg(0, 4, "On commence lundi avec les baguettes.")],
                       _micro=[seg(9, 12, "On commence lundi avec les baguettes.")])
    assert len(engine.run()["segments"]) == 2


@pytest.mark.parametrize("silent", ["call", "_micro"])
def test_a_silent_track_is_said_not_hidden(engine, silent):
    engine.said.update(call=[seg(0, 1, "Oui")], _micro=[seg(2, 3, "Non")])
    engine.said[silent] = []
    meta = engine.run()
    assert len(meta["segments"]) == 1 and any("Aucune parole" in w for w in meta["warnings"])


def test_half_a_call_never_looks_complete(engine):
    engine.said.update(call=RuntimeError("CUDA out of memory"), _micro=[seg(0, 1, "Oui")])
    with pytest.raises(RuntimeError):
        engine.run()
    assert not list(engine.folder.glob("transcript.*"))
    jobs.clear()
    _load_jobs_from_disk()  # as after Docker was killed half way
    assert not jobs


def test_the_two_tracks_never_overwrite_each_other(client, project):  # noqa: F811
    files = {"file": ("_micro.webm", b"xx"), "mic": ("b.webm", b"yyy")}
    job_id = client.post("/api/upload", files=files).json()["job_id"]
    settle(client, job_id)
    assert sorted(p.read_bytes() for p in (project / "input" / "video" / job_id).iterdir()) == [b"xx", b"yyy"]


def test_both_tracks_are_kept_then_erased(client, project):  # noqa: F811
    files = {"file": ("Appel.webm", b"xx"), "mic": ("Appel micro.webm", b"yyy")}
    job_id = client.post("/api/upload", files=files).json()["job_id"]
    settle(client, job_id)
    assert "3 bytes" in client.get(f"/api/jobs/{job_id}/download/txt").text
    folder = project / "input" / "video" / job_id
    assert len(list(folder.iterdir())) == 2
    jobs.clear()
    _load_jobs_from_disk()
    assert client.get(f"/api/jobs/{job_id}").json()["mic_path"]
    client.delete(f"/api/jobs/{job_id}?delete_files=true&delete_audio=true")
    assert not folder.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("sound, mute", [("anullsrc=r=48000", True), ("sine=440", False)])
def test_a_mute_track_is_told_from_one_without_speech(tmp_path, sound, mute):
    from app.transcriber import _is_mute
    track = tmp_path / "track.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", sound, "-t", "1", str(track)], check=True)
    assert _is_mute(str(track)) is mute
