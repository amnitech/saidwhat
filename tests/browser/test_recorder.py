"""The recorder in a real Chromium."""
import pytest

pytest.importorskip("playwright.sync_api", reason="needs playwright and its Chromium, see the README")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

from tests.browser.test_workflow import home, page, server, shows  # noqa: E402, F401


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chromium", ignore_default_args=["--mute-audio"], args=[
            "--autoplay-policy=no-user-gesture-required", "--use-fake-device-for-media-stream",
            "--use-fake-ui-for-media-stream"])
        yield b
        b.close()


def record(page, seconds=1.3):  # noqa: F811
    page.click("#recMic")
    expect(page.locator("#recStop")).to_be_visible()
    page.wait_for_timeout(int(seconds * 1000))


def test_a_recorder_that_dies_is_reported(page):  # noqa: F811
    record(page)
    page.evaluate("recording.tracks[0].rec.stop()")
    expect(page.locator("#feedback")).to_contain_text("stopped by itself")
    shows(page, "Words of Micro")


def test_sharing_stopped_from_the_browser_ends_the_call(page):  # noqa: F811
    record(page)
    page.evaluate("recording.streams[0].getTracks()[0].dispatchEvent(new Event('ended'))")
    shows(page, "Words of Micro")
    assert not page.evaluate("recorderBusy()")


def test_a_failed_send_keeps_the_recording(page):  # noqa: F811
    page.route("**/api/upload**", lambda r: r.abort())
    record(page)
    expect(page.locator("#recPc")).to_have_count(0)
    page.click("#recStop")
    expect(page.locator("a.kept")).to_have_count(1)
    page.unroute("**/api/upload**")
    page.click("#recRetry")
    shows(page, "Words of Micro")
    home(page)
    expect(page.locator("#recRecover")).to_have_count(0)


def test_later_is_only_offered_when_a_copy_exists(page):  # noqa: F811
    page.route("**/api/upload**", lambda r: r.abort())
    page.evaluate("() => { vault.add = () => Promise.reject(new Error('quota')); }")
    record(page)
    page.click("#recStop")
    expect(page.locator("#recRetry")).to_be_visible()
    expect(page.get_by_role("button", name="Come back later")).to_have_count(0)


def test_a_closed_tab_loses_nothing(page):  # noqa: F811
    record(page, 3.3)
    url, context = page.url, page.context
    page.close()  # no question asked, as in a crash
    again = context.new_page()
    again.goto(url)
    expect(again.locator(".banner")).to_contain_text("was not sent")
    again.click("#recRecover")
    shows(again, "Words of Micro")
    home(again)
    expect(again.locator("#recRecover")).to_have_count(0)


def test_a_recording_running_in_another_tab_is_not_offered(page):  # noqa: F811
    record(page)
    other = page.context.new_page()
    other.goto(page.url)
    expect(other.locator("#recCall")).to_be_visible()
    expect(other.locator("#recRecover")).to_have_count(0)


def test_a_discarded_recording_is_erased(page):  # noqa: F811
    record(page)
    page.get_by_role("button", name="Discard").click()
    page.get_by_role("button", name="Erase").click()
    expect(page.locator("#recCall")).to_be_visible()
    expect(page.locator("#recRecover")).to_have_count(0)
    assert page.evaluate("vault.sessions()") == []


def test_sharing_without_sound_is_explained(page):  # noqa: F811
    page.evaluate("""() => { navigator.mediaDevices.getDisplayMedia = async () =>
        document.createElement('canvas').captureStream(); }""")
    page.click("#recCall")
    expect(page.locator("#feedback")).to_contain_text("was not shared")
    expect(page.locator("#recCall")).to_be_enabled()
