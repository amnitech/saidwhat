"""The main workflow in a real browser, with a fake engine and provider."""
import asyncio
import socket
import threading
import time

import pytest
import uvicorn

pytest.importorskip("playwright.sync_api", reason="needs playwright and its Chromium, see the README")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

import app.analyzer as analyzer  # noqa: E402
import app.main as main_mod  # noqa: E402
from app.main import app, jobs  # noqa: E402
from tests.fakes import fake_transcriber  # noqa: E402


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def server(project, monkeypatch):
    monkeypatch.setattr(main_mod, "transcribe_file", fake_transcriber(project))
    jobs.clear()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=srv.run)
    thread.start()
    while not srv.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(10)
    jobs.clear()


@pytest.fixture
def page(browser, server):
    context = browser.new_context(locale="en-US")
    pg = context.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(server)
    yield pg
    context.close()
    assert errors == []


def drop(page, name):
    page.set_input_files("#fileInput", {"name": name, "mimeType": "audio/mpeg", "buffer": b"xx"})


def shows(page, text):
    expect(page.locator("#transcriptPanel")).to_contain_text(text)


def row(page, name):
    return page.locator(".job-item", has_text=name)


def answer(monkeypatch, *parts, error=None):
    async def stream(**kw):
        for part in parts:
            yield part
        if error:
            raise RuntimeError(error)
    monkeypatch.setattr(analyzer, "stream_ollama", stream)


def test_default_analysis_is_the_configured_one(page):
    expect(page.locator("#patternSelect")).to_have_value("summarize_meeting")


def test_transcribe_then_analyze_without_clicking_again(page, monkeypatch):
    answer(monkeypatch, "# Summary\n\nAll good")
    drop(page, "slow-meeting.mp3")
    shows(page, "Words of slow-meeting.mp3")
    page.click("#analyzeBtn", timeout=2000)
    expect(page.locator("#analysisPanel")).to_contain_text("All good")
    expect(page.locator("#dlAnalysis")).to_be_visible()
    expect(page.locator("#analyzeBtn")).to_be_enabled()
    with page.expect_download() as dl:
        page.click("#dlAnalysis")
    assert "All good" in dl.value.path().read_text()


def test_failed_analysis_can_be_retried(page, monkeypatch):
    answer(monkeypatch, "Half", error="provider died")
    drop(page, "meeting.mp3")
    shows(page, "Words of meeting.mp3")
    page.click("#analyzeBtn")
    expect(page.locator("#analysisPanel .warning")).to_contain_text("provider died")
    expect(page.locator("#analysisPanel")).to_contain_text("Half")
    answer(monkeypatch, "Second try")
    page.click("#analyzeBtn")
    expect(page.locator("#analysisPanel")).to_contain_text("Second try")
    expect(page.locator("#analysisPanel .warning")).to_have_count(0)


def test_failed_transcription_never_shows_another_recording(page):
    drop(page, "client-a.mp3")
    shows(page, "Words of client-a.mp3")
    drop(page, "broken-b.mp3")
    shows(page, "CUDA out of memory")
    row(page, "client-a").click()
    shows(page, "Words of client-a.mp3")
    row(page, "broken-b").click()
    shows(page, "CUDA out of memory")
    expect(page.locator("#transcriptPanel")).not_to_contain_text("client-a")
    expect(page.locator("#speakerPanel")).to_have_count(0)
    expect(page.locator("#analyzeBtn")).to_be_disabled()


def test_late_answer_never_replaces_the_selection(page):
    for name in ("first.mp3", "second.mp3"):
        drop(page, name)
        shows(page, f"Words of {name}")
    first = next(j.id for j in jobs.values() if j.filename == "first.mp3")
    page.evaluate("""id => { const real = window.fetch; window.fetch = async (u, ...a) => {
        const r = await real(u, ...a);
        if (String(u).includes(id)) { await new Promise(ok => setTimeout(ok, 400)); window.late = true; }
        return r; } }""", first)
    row(page, "first").click()
    row(page, "second").click()
    page.wait_for_function("window.late")
    page.wait_for_timeout(1500)  # several late answers follow each other: let them all land
    shows(page, "Words of second.mp3")
    expect(page.locator("#transcriptPanel")).not_to_contain_text("first.mp3")


def test_long_import_does_not_steal_the_screen(page):
    for name in ("open.mp3", "other.mp3"):
        drop(page, name)
        shows(page, f"Words of {name}")
    page.evaluate("""() => { const real = window.fetch; window.fetch = async (u, ...a) => {
        if (String(u).includes('/api/upload')) await new Promise(ok => setTimeout(ok, 700));
        return real(u, ...a); } }""")
    drop(page, "long-import.mp3")
    row(page, "open.mp3").click()
    expect(row(page, "long-import")).to_be_visible()
    page.wait_for_timeout(500)
    shows(page, "Words of open.mp3")


def test_older_analysis_cannot_mix_with_the_one_being_written(page, monkeypatch):
    answer(monkeypatch, "Older")
    drop(page, "meeting.mp3")
    shows(page, "Words of meeting.mp3")
    page.click("#analyzeBtn")
    expect(page.locator("#analysisHistory")).to_be_enabled()
    expect(page.locator("#analysisPanel")).to_contain_text("Older")

    async def slow(**kw):
        yield "Newer"
        await asyncio.sleep(1)
        yield " text"
    monkeypatch.setattr(analyzer, "stream_ollama", slow)
    page.click("#analyzeBtn")
    expect(page.locator("#analysisHistory")).to_be_disabled()
    expect(page.locator("#analysisPanel")).to_have_text("Newer text")
    expect(page.locator("#analysisHistory")).to_be_enabled()


def test_speakers_of_one_recording_do_not_leak_into_the_next(page):
    drop(page, "client-a.mp3")
    expect(page.locator("[data-speaker]")).to_have_count(1)
    drop(page, "slow-b.mp3")
    expect(row(page, "slow-b")).to_be_visible()
    expect(page.locator("[data-speaker]")).to_have_count(0)


def test_background_recording_ends_in_the_list(page):
    drop(page, "slow-1.mp3")
    expect(row(page, "slow-1")).to_be_visible()
    drop(page, "quick-2.mp3")
    expect(row(page, "slow-1").locator(".badge")).to_have_attribute("title", "transcribed", timeout=8000)


def test_speaker_name_with_quotes(page):
    drop(page, "meeting.mp3")
    page.fill("[data-speaker]", 'Jean "JJ" Dupont')
    page.click("#saveSpeakersBtn")
    shows(page, '[Jean "JJ" Dupont]')
    expect(page.locator("[data-speaker]")).to_have_value('Jean "JJ" Dupont')


def test_missing_speakers_are_explained(page):
    drop(page, "nospeaker.mp3")
    shows(page, "Locuteurs non détectés")
    shows(page, "Words of nospeaker.mp3")


def test_delete_also_erases_the_audio(page, project):
    drop(page, "private.mp3")
    shows(page, "Words of private.mp3")
    row(page, "private").hover()
    row(page, "private").locator(".job-delete").click()
    expect(page.locator("#deleteAudio")).to_be_checked()
    page.click("#deleteForm button[type=submit]")
    expect(row(page, "private")).to_have_count(0)
    assert not list((project / "input").rglob("private.mp3"))
