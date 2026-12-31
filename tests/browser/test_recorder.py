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


# A shared screen whose sound can be turned on and off.
SCREEN = """() => { window.shares = 0; navigator.mediaDevices.getDisplayMedia = async () => {
    window.shares++; const c = new AudioContext(), o = c.createOscillator(), g = c.createGain(), d = c.createMediaStreamDestination();
    g.gain.value = window.loud || 0; o.connect(g).connect(d); o.start(); await c.resume();
    d.stream.addTrack(document.createElement('canvas').captureStream(1).getVideoTracks()[0]); return d.stream; }; }"""


def test_a_silent_computer_is_said_and_can_be_shared_again(page):  # noqa: F811
    page.evaluate(SCREEN)
    page.click("#recCall")
    expect(page.locator("#recMicro .state")).to_have_text("Receiving")
    expect(page.locator("#recPc .state")).to_have_text("Nothing yet")
    page.evaluate("recording.tracks[0].since -= 8000")
    expect(page.locator("#recAlarm")).to_contain_text("No computer sound is being recorded")
    page.evaluate("window.loud = .5")
    page.get_by_role("button", name="Share the sound again").click()
    expect(page.locator("#recPc .state")).to_have_text("Receiving")
    expect(page.locator("#recAlarm")).to_be_hidden()
    assert page.evaluate("[shares, recording.tracks.length, recording.streams.length]") == [2, 2, 2]
    page.click("#recStop")
    shows(page, "Words of Appel")


def test_refusing_to_share_again_changes_nothing(page):  # noqa: F811
    page.evaluate(SCREEN)
    page.click("#recCall")
    expect(page.locator("#recStop")).to_be_visible()
    page.evaluate("""() => { recording.tracks[0].since -= 8000;
        navigator.mediaDevices.getDisplayMedia = async () => { throw new DOMException('', 'NotAllowedError') }; }""")
    page.get_by_role("button", name="Share the sound again").click()
    expect(page.locator("#feedback")).to_contain_text("goes on as before")
    assert page.evaluate("recording.tracks.every(t => t.rec.state === 'recording')")


def test_an_allowed_microphone_opens_before_the_capture(page):  # noqa: F811
    page.evaluate(SCREEN)
    page.evaluate("""() => { window.order = []; const m = navigator.mediaDevices;
        for (const k of ['getUserMedia', 'getDisplayMedia']) { const f = m[k].bind(m); m[k] = (...a) => { order.push(k); return f(...a) } }
        navigator.permissions.query = async () => ({state: 'granted'}); }""")
    page.click("#recCall")
    expect(page.locator("#recStop")).to_be_visible()
    assert page.evaluate("order") == ["getUserMedia", "getDisplayMedia"]
    assert page.evaluate("[recording.tracks[0].pc, recording.streams[0].getVideoTracks().length]") == [True, 1]


def test_a_silent_tab_is_named_as_such(page):  # noqa: F811
    page.evaluate(SCREEN)
    page.evaluate("""() => { const f = MediaStreamTrack.prototype.getSettings;
        MediaStreamTrack.prototype.getSettings = function () { return {...f.call(this), displaySurface: 'browser'} }; }""")
    page.click("#recCall")
    expect(page.locator("#recStop")).to_be_visible()
    page.evaluate("recording.tracks[0].since -= 8000")
    expect(page.locator("#recAlarm")).to_contain_text("You are sharing a tab")


def test_the_browser_only_cancels_echo_without_a_call(page):  # noqa: F811
    page.evaluate(SCREEN)
    page.evaluate("""() => { window.cancel = []; const m = navigator.mediaDevices, f = m.getUserMedia.bind(m);
        m.getUserMedia = c => { window.cancel.push(c.audio.echoCancellation); return f(c) }; }""")
    page.click("#recCall")
    page.get_by_role("button", name="Discard").click()
    page.get_by_role("button", name="Erase").click()
    page.click("#recMic")
    expect(page.locator("#recStop")).to_be_visible()
    assert page.evaluate("window.cancel") == [False, True]
