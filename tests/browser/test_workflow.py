"""The main workflow in a real browser, with a fake engine and provider."""
import json
import socket
import threading
import time

import pytest
import uvicorn

pytest.importorskip("playwright.sync_api", reason="needs playwright and its Chromium, see the README")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

import app.analyzer as analyzer  # noqa: E402
import app.main as main_mod  # noqa: E402
from app import workspace  # noqa: E402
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


@pytest.fixture
def demo(page):
    page.get_by_role("button", name="Open the fictional example").click()
    expect(page.locator("#title")).to_have_text("Léa, essai sur les baguettes")
    return page


def drop(page, *names):
    page.set_input_files("#files", [{"name": n, "mimeType": "audio/mpeg", "buffer": b"xx"} for n in names])


def shows(page, text):
    expect(page.locator("#content")).to_contain_text(text)


def home(page):
    page.click("#home")
    expect(page.locator("#recCall")).to_be_visible()


def row(page, name):
    return page.locator(".item", has_text=name)


def model(monkeypatch, *answers, error=None):
    left = list(answers)

    async def models():
        return ["magistral:latest"]

    async def stream(**kw):
        if error:
            raise RuntimeError(error)
        yield left.pop(0)
    monkeypatch.setattr(workspace, "installed_models", models)
    monkeypatch.setattr(analyzer, "stream_ollama", stream)


def order(page):
    page.locator("dialog").get_by_role("button", name="Write the report").click()


REPORT = [json.dumps({"title": "A call", "summary": [{"text": "All good", "evidence": [1]}]}),
          json.dumps({"checks": [{"n": 1, "supported": "yes"}]})]


# --- one recording among others ---

def test_a_file_becomes_a_text(page):
    drop(page, "slow-meeting.mp3")
    expect(page.locator("#stage")).to_contain_text("Writing the text")
    shows(page, "Words of slow-meeting.mp3")
    page.reload()
    shows(page, "Words of slow-meeting.mp3")


def test_several_files_end_in_the_list(page):
    drop(page, "slow-1.mp3", "quick-2.mp3")
    expect(row(page, "slow-1")).to_be_visible()
    expect(row(page, "slow-1").locator(".state")).to_have_text("Ready", timeout=8000)
    row(page, "quick-2").click()
    shows(page, "Words of quick-2.mp3")


def test_failed_transcription_never_shows_another_recording(page):
    drop(page, "client-a.mp3")
    shows(page, "Words of client-a.mp3")
    drop(page, "broken-b.mp3")
    expect(page.locator("#stage")).to_contain_text("CUDA out of memory")
    expect(page.locator("#workspace")).to_be_hidden()
    home(page)
    row(page, "client-a").click()
    shows(page, "Words of client-a.mp3")
    home(page)
    row(page, "broken-b").click()
    expect(page.locator("#stage")).to_contain_text("CUDA out of memory")
    expect(page.get_by_role("button", name="Try again")).to_be_visible()


def test_late_answer_never_replaces_the_selection(page):
    drop(page, "first.mp3", "second.mp3")
    expect(row(page, "second")).to_be_visible()
    first = next(j.id for j in jobs.values() if j.filename == "first.mp3")
    expect(row(page, "second").locator(".state")).to_have_text("Ready")
    page.evaluate("""id => { const real = window.fetch; window.fetch = async (u, ...a) => {
        const r = await real(u, ...a);
        if (String(u).includes(id)) { await new Promise(ok => setTimeout(ok, 700)); window.late = true; }
        return r; } }""", first)
    row(page, "first").click()
    home(page)
    row(page, "second").click()
    page.wait_for_function("window.late")
    page.wait_for_timeout(1500)  # several late answers follow each other: let them all land
    shows(page, "Words of second.mp3")
    expect(page.locator("#content")).not_to_contain_text("first.mp3")


def test_long_import_does_not_steal_the_screen(page):
    drop(page, "open.mp3")
    shows(page, "Words of open.mp3")
    page.evaluate("""() => { const real = window.fetch; window.fetch = async (u, ...a) => {
        if (String(u).includes('/api/upload')) { await new Promise(ok => setTimeout(ok, 700)); window.sent = true; }
        return real(u, ...a); } }""")
    drop(page, "long-import.mp3")
    home(page)
    row(page, "open").click()
    page.wait_for_function("window.sent")
    page.wait_for_timeout(500)
    shows(page, "Words of open.mp3")
    home(page)
    expect(row(page, "long-import")).to_be_visible()


def test_missing_speakers_are_explained(page):
    drop(page, "nospeaker.mp3")
    expect(page.locator("#notice")).to_contain_text("Speakers not detected")
    shows(page, "Words of nospeaker.mp3")


def test_a_text_without_sound_stays_readable(page):
    drop(page, "meeting.mp3")  # two bytes: nothing to play
    expect(page.locator("#notice")).to_contain_text("Sound unreadable")
    expect(page.locator("footer")).to_be_hidden()
    shows(page, "Words of meeting.mp3")


def test_delete_also_erases_the_audio(page, project):
    drop(page, "private.mp3")
    shows(page, "Words of private.mp3")
    page.click("#erase")
    page.locator("dialog").get_by_role("button", name="Delete").click()
    expect(page.locator("#recCall")).to_be_visible()
    expect(row(page, "private")).to_have_count(0)
    assert not list((project / "input").rglob("private.mp3"))


# --- review ---

def test_three_occurrences_are_corrected_and_undone_together(demo):
    expect(demo.locator("#pending")).to_have_text("7 to check")
    demo.get_by_role("button", name="See the 3 occurrences").click()
    demo.locator("dialog").get_by_role("button", name="Accept (3)").click()
    expect(demo.locator("#pending")).to_have_text("4 to check")
    expect(demo.locator(".changed", has_text="Levéo")).to_have_count(3)
    expect(demo.locator(".changed").first).to_have_attribute("title", "Heard: le vélo")
    demo.keyboard.press("Control+z")
    expect(demo.locator("#pending")).to_have_text("7 to check")
    expect(demo.locator(".changed")).to_have_count(0)
    demo.keyboard.press("Control+Shift+z")
    expect(demo.locator(".changed", has_text="Levéo")).to_have_count(3)


def test_everything_can_be_reviewed_from_the_keyboard(demo):
    for left in range(6, 0, -1):
        demo.keyboard.press("y" if left % 2 else "x")
        expect(demo.locator("#pending")).to_have_text(f"{left} to check")
    demo.keyboard.press("y")
    expect(demo.locator("#pending")).to_have_text("Doubts settled")


def test_a_word_corrected_by_hand_teaches_the_vocabulary(demo):
    demo.locator(".word", has_text="croissants").first.dblclick()
    demo.locator("dialog input").fill("croissants chauds,")
    demo.locator("dialog").get_by_role("button", name="Save").click()
    demo.locator("dialog").get_by_role("button", name="Yes, remember").click()
    expect(demo.locator(".changed")).to_have_text("croissants chauds,")
    demo.click("[data-view=lexicon]")
    expect(demo.locator(".row", has_text="croissants chauds")).to_contain_text("“croissants”")


def test_a_change_made_elsewhere_is_not_overwritten(demo):
    other = demo.context.new_page()
    other.goto(demo.url)
    expect(other.locator("#pending")).to_have_text("7 to check")
    other.keyboard.press("y")
    expect(other.locator("#pending")).to_have_text("6 to check")
    demo.keyboard.press("x")
    expect(demo.locator("#feedback")).to_contain_text("changed in another window")
    expect(demo.locator("#pending")).to_have_text("6 to check")
    expect(demo.locator(".changed")).to_have_count(1)


def test_speaker_name_with_quotes(page):
    drop(page, "meeting.mp3")
    page.get_by_role("button", name="Voice 1").click()
    page.locator("dialog input").fill('Jean <b>"JJ"</b> Dupont')
    page.locator("dialog").get_by_role("button", name="Save").click()
    expect(page.locator(".speaker")).to_have_text('Jean <b>"JJ"</b> Dupont')
    drop(page, "other.mp3")  # a name belongs to one recording
    shows(page, "Words of other.mp3")
    expect(page.locator(".speaker")).to_have_text("Voice 1")


def test_a_passage_given_to_the_other_voice(demo):
    first = demo.locator(".turn .speaker").first
    before = first.inner_text()
    first.click()
    demo.locator("dialog .option").first.click()
    expect(demo.locator(".turn .speaker").first).not_to_have_text(before)


# --- report ---

def test_a_failed_report_can_be_retried(page, monkeypatch):
    drop(page, "meeting.mp3")
    shows(page, "Words of meeting.mp3")
    page.click("[data-view=brief]")
    model(monkeypatch, error="provider died")
    page.get_by_role("button", name="Write the report").click()
    order(page)
    shows(page, "provider died")
    model(monkeypatch, *REPORT)
    page.get_by_role("button", name="Write the report").click()
    order(page)
    shows(page, "All good")
    expect(page.locator("#content .error")).to_have_count(0)
    expect(page.locator("#title")).to_have_text("A call")
    page.click("#export")
    with page.expect_download() as dl:
        page.click("[data-export=md]")
    assert "- All good [00:00]" in dl.value.path().read_text("utf-8")


def test_without_a_local_model_nothing_is_sent(page, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    async def none():
        return None
    monkeypatch.setattr(workspace, "installed_models", none)
    drop(page, "meeting.mp3")
    shows(page, "Words of meeting.mp3")
    page.click("[data-view=brief]")
    page.get_by_role("button", name="Write the report").click()
    expect(page.locator("dialog")).to_contain_text("Ollama is not responding")
    expect(page.locator("dialog .primary")).to_be_disabled()


def test_the_screen_is_wholly_translated(demo):
    for view in ("text", "brief", "lexicon"):
        demo.click(f"[data-view={view}]")
        demo.wait_for_timeout(200)
        labels = demo.evaluate("""() => [...document.querySelectorAll('header button, #review *, h2, #content button.primary, #content label')]
            .flatMap(n => [n.title, n.childElementCount ? '' : n.textContent])""")
        assert not {"Texte", "Compte rendu", "Décisions", "Vocabulaire", "Ajouter", "Modifier un mot"} & set(labels)


def test_an_agreement_is_only_for_the_recording_on_screen(page, monkeypatch):
    drop(page, "first.mp3", "second.mp3")
    expect(row(page, "second").locator(".state")).to_have_text("Ready")
    model(monkeypatch, *REPORT)
    ids = {j.filename: j.id for j in jobs.values()}
    page.click(f"[data-id='{ids['first.mp3']}']")
    shows(page, "Words of first.mp3")
    page.evaluate("""() => { const real = window.fetch; window.asked = []; window.fetch = async (u, o) => {
        if (String(u).endsWith('/report')) window.asked.push(u);
        const r = await real(u, o);
        if (o?.method === 'PUT') { await new Promise(ok => setTimeout(ok, 900)); window.late = true; }
        return r; } }""")
    page.click("[data-view=brief]")
    page.get_by_role("button", name="Write the report").click()
    order(page)
    home(page)
    page.click(f"[data-id='{ids['second.mp3']}']")
    shows(page, "Words of second.mp3")
    page.wait_for_function("window.late")
    page.wait_for_timeout(300)
    assert page.evaluate("window.asked") == []


# --- vocabulary ---

def test_a_glossary_is_pasted_and_used(page):
    page.get_by_role("button", name="Vocabularies").click()
    page.get_by_role("button", name="Import a glossary").click()
    page.locator("dialog textarea").fill("| heard | means |\n|---|---|\n| Words | Swords |")
    expect(page.locator(".preview")).to_have_text("Words → Swords")
    page.locator("dialog").get_by_role("button", name="Import").click()
    expect(page.locator(".row")).to_contain_text("Swords")
    home(page)
    drop(page, "meeting.mp3")
    expect(page.locator("#pending")).to_have_text("1 to check")
    page.get_by_role("button", name="Yes").click()
    shows(page, "Swords of meeting.mp3")


def test_unknown_names_are_confirmed_or_corrected_everywhere(demo):
    expect(demo.locator("#notice")).to_contain_text("1 unknown name or word to confirm.")
    demo.get_by_role("button", name="Review them").click()
    dialog = demo.locator("dialog")
    lea = dialog.locator(".stranger", has_text="Léa").first
    expect(lea).to_contain_text("2 times")
    lea.get_by_role("button", name="Correct").click()
    save = dialog.get_by_role("button", name="Correct all 2")
    expect(save).to_be_disabled()
    dialog.locator(".fix input").first.fill("Leïa")
    dialog.locator(".fix input").first.press("Enter")
    expect(demo.locator(".changed", has_text="Leïa")).to_have_count(2)
    expect(dialog).to_contain_text("All confirmed")
    demo.keyboard.press("Escape")
    expect(demo.locator("#notice")).to_be_hidden()
    demo.click("[data-view=lexicon]")
    expect(demo.locator(".row", has_text="Leïa")).to_contain_text("“Léa”")


def test_a_confirmed_name_is_remembered_and_can_be_undone(demo):
    demo.get_by_role("button", name="Review them").click()
    demo.locator("dialog").get_by_role("button", name="Right", exact=True).click()
    expect(demo.locator("dialog")).to_contain_text("All confirmed")
    demo.keyboard.press("Escape")
    expect(demo.locator(".changed")).to_have_count(0)
    demo.click("[data-view=lexicon]")
    expect(demo.locator(".row", has_text="Léa")).to_have_count(1)


def test_nothing_found_does_not_claim_the_text_is_right(page):
    drop(page, "call.mp3")
    page.locator("#title").wait_for()
    expect(page.locator("#pending")).to_have_text("Nothing close to the vocabulary")
    expect(page.locator("#notice")).to_contain_text("The rest was not checked.")


def two_strangers(page):
    """The demo has one unknown name, in two places: make it two questions."""
    page.evaluate("""() => { const [s]=doc.strangers;
        doc.strangers=[{...s,places:[s.places[0]]},{...s,text:"D'Angello",places:[{...s.places[1],before:"D'"}]}]; render(); }""")
    page.get_by_role("button", name="Review them").click()


def test_a_correction_being_typed_survives_another_one(demo):
    two_strangers(demo)
    rows = demo.locator("dialog .stranger")
    rows.nth(1).get_by_role("button", name="Correct").click()
    rows.nth(1).locator("input").first.fill("Lina")
    demo.evaluate("showStrangers()")  # what happens once another answer is saved
    expect(rows.nth(1).locator("input").first).to_have_value("Lina")
    demo.locator("dialog").get_by_role("button", name="All the rest is right").click()
    expect(demo.locator("#pending")).to_have_text("7 to check")
    assert demo.evaluate("doc.entries.at(-1).ids.length") == 1  # the word being corrected was not confirmed


def test_sending_twice_saves_once(demo):
    demo.get_by_role("button", name="Review them").click()
    demo.locator("dialog").get_by_role("button", name="Correct").click()
    demo.locator(".fix input").first.fill("Leïa")
    demo.route("**/terms", lambda r: (time.sleep(0.4), r.continue_()))
    demo.evaluate("""() => { const f=document.querySelector('.fix'), i=f.querySelector('input'); f.requestSubmit(); i.value='Lia'; i.oninput();
        window.again=setInterval(()=>f.requestSubmit(),40); setTimeout(()=>clearInterval(window.again),350); }""")
    expect(demo.locator("dialog")).to_contain_text("All confirmed")
    assert demo.evaluate("doc.entries.length") == 1
    expect(demo.locator(".changed", has_text="Leïa")).to_have_count(2)


def test_a_whole_name_typed_back_keeps_one_prefix(demo):
    two_strangers(demo)
    demo.locator(".stranger").nth(1).get_by_role("button", name="Correct").click()
    demo.locator(".fix input").first.fill("D’Angelo")
    demo.locator(".fix input").first.press("Enter")
    expect(demo.locator(".changed", has_text="Angelo")).to_have_text("D’Angelo.")
