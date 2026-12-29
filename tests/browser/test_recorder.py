"""The recorder in a real Chromium."""
import pytest

pytest.importorskip("playwright.sync_api", reason="needs playwright and its Chromium, see the README")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

from tests.browser.test_workflow import page, server, shows  # noqa: E402, F401


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chromium", ignore_default_args=["--mute-audio"], args=[
            "--autoplay-policy=no-user-gesture-required", "--use-fake-device-for-media-stream",
            "--use-fake-ui-for-media-stream"])
        yield b
        b.close()


def test_a_recorder_that_dies_is_reported(page):  # noqa: F811
    page.click("#recMic")
    expect(page.locator("#recLive")).to_be_visible()
    page.wait_for_timeout(1200)
    page.evaluate("recording.tracks[0].rec.stop()")
    expect(page.locator("#recNote")).to_contain_text("stopped by itself")
    shows(page, "Words of Micro")


def test_sharing_stopped_from_the_browser_ends_the_call(page):  # noqa: F811
    page.click("#recMic")
    expect(page.locator("#recLive")).to_be_visible()
    page.wait_for_timeout(1200)
    page.evaluate("recording.streams[0].getTracks()[0].dispatchEvent(new Event('ended'))")
    shows(page, "Words of Micro")
    expect(page.locator("#recIdle")).to_be_visible()


def test_a_failed_send_keeps_the_recording(page):  # noqa: F811
    page.route("**/api/upload**", lambda r: r.abort())
    page.click("#recMic")
    expect(page.locator("#recLive")).to_be_visible()
    expect(page.locator("#recPcRow")).to_be_hidden()
    page.wait_for_timeout(1200)
    page.click("#recStop")
    expect(page.locator("#recKept a")).to_have_count(1)
    page.unroute("**/api/upload**")
    page.click("#recRetry")
    shows(page, "Words of Micro")


def test_sharing_without_sound_is_explained(page):  # noqa: F811
    page.evaluate("""() => { navigator.mediaDevices.getDisplayMedia = async () =>
        document.createElement('canvas').captureStream(); HTMLCanvasElement.prototype.getContext; }""")
    page.click("#recCall")
    expect(page.locator("#recNote")).to_contain_text("was not shared")
    expect(page.locator("#recIdle")).to_be_visible()
