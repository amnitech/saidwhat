"""A real shared tab, recorded: is each track what it claims to be?"""
import shutil
import subprocess
from array import array

import pytest

pytest.importorskip("playwright.sync_api", reason="needs playwright and its Chromium, see the README")
from playwright.sync_api import Error, expect, sync_playwright  # noqa: E402

from app.main import jobs  # noqa: E402
from tests.browser.test_workflow import server, shows  # noqa: E402, F401

TONE = """() => { document.title = 'SOURCE'; const c = new AudioContext(), o = c.createOscillator();
    o.connect(c.destination); o.start(); window.c = c; return c.resume(); }"""


# With its fake devices, Chromium replaces the shared tab as well. Here the tab is
# really captured, and only the microphone is replaced, by another note.
MIC = """() => { navigator.mediaDevices.getUserMedia = async () => {
    const c = new AudioContext(), o = c.createOscillator(), d = c.createMediaStreamDestination();
    o.frequency.value = 1500; o.connect(d); o.start(); await c.resume(); return d.stream; }; }"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chromium", ignore_default_args=["--mute-audio"], args=[
            "--autoplay-policy=no-user-gesture-required", "--auto-select-tab-capture-source-by-title=SOURCE"])
        yield b
        b.close()


def note(path):
    """The main frequency, in Hz, of the second half of a recording."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    samples = array("h", raw)
    half = samples[len(samples) // 2:]
    assert max(half) > 300, "silent"
    return sum(x < 0 <= y for x, y in zip(half, half[1:])) * 16000 / len(half)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_each_track_holds_its_own_sound(browser, server):  # noqa: F811
    context = browser.new_context(locale="en-US")
    source, page = context.new_page(), context.new_page()
    source.goto(server)
    source.evaluate(TONE)
    page.goto(server)
    page.evaluate(MIC)
    page.click("#recCall")
    expect(page.locator("#recLive")).to_be_visible()
    assert page.evaluate("recording.streams[0].getVideoTracks()[0].getSettings().displaySurface") == "browser"
    page.wait_for_function("document.querySelector('#recPcLevel').value > 0.05")
    page.wait_for_timeout(4000)
    # Chromium 145 under Playwright crashes when a tab capture ends, on any page.
    # Only that last call is held back: what was recorded and sent is real.
    page.evaluate("recording.streams[0].getTracks().forEach(tr => { tr.stop = () => {}; })")
    page.click("#recStop")
    shows(page, "[Autres] Words of Appel")
    expect(page.locator("#recIdle")).to_be_visible()
    job = next(iter(jobs.values()))
    assert note(job.file_path) == pytest.approx(440, rel=0.1)
    assert note(job.mic_path) == pytest.approx(1500, rel=0.1)
    try:
        context.close()
    except Error as e:  # the same crash, once everything is checked
        assert "has been closed" in str(e)
