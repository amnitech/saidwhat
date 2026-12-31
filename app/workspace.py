"""Routes of the reading screen: text, sound, corrections, vocabulary, report."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from app import brief, review, sound, vocabulary
from app.config import get_config
from app.models import Job, JobStatus
from app.store import jobs, spawn

logger = logging.getLogger(__name__)
router = APIRouter()

READY = (JobStatus.TRANSCRIBED, JobStatus.ANALYZING, JobStatus.DONE)
DEMO_DIR = Path(__file__).resolve().parent / "demo"
_reports: dict[str, dict] = {}  # job id -> {"running": what, "error": text}


# --- helpers ---------------------------------------------------------------

def folder_of(job_id: str) -> Path:
    return get_config().project_dir / "output" / "jobs" / job_id


def _job(job_id: str, ready: bool = True) -> Job:
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Enregistrement introuvable")
    if ready and job.status not in READY:
        raise HTTPException(409, "Le texte n'est pas encore écrit")
    return job


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(404 if "introuvable" in str(exc) else 400, str(exc))


@contextmanager
def editing(job: Job):
    """One writer at a time, and none once the recording is deleted: a late
    save would bring its folder back."""
    with review.lock(job.id):
        if jobs.get(job.id) is not job:
            raise HTTPException(404, "Enregistrement introuvable")
        yield


def voice_name(job: Job, english: bool = False):
    """What to call a voice, in a report or an export."""
    labels = [k for k in job.speakers if k.startswith("SPEAKER_")]
    fixed = {"Moi": "Me", "Autres": "Others"} if english else {}

    def name(label: str | None) -> str:
        if not label:
            return "?"
        if job.speakers.get(label):
            return job.speakers[label]
        if label in labels:
            return f"{'Voice' if english else 'Voix'} {labels.index(label) + 1}"
        return fixed.get(label, label)
    return name


def read(job: Job) -> tuple[dict, dict, list[dict]]:
    folder = folder_of(job.id)
    try:
        data = review.transcript(folder)
    except (OSError, ValueError) as exc:
        raise HTTPException(500, f"Texte illisible sur le disque : {exc}")
    state = review.load(folder)
    return data, state, review.project(data, state)


def title_of(job: Job, state: dict, segments: list[dict] | None = None) -> str:
    if state["title"]:
        return state["title"]
    return review.local_title(segments or [], job.detected_language or "fr") or Path(job.filename).stem


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError) as exc:
        logger.warning("Unreadable %s: %s", path, exc)
        return None


def view(job: Job, whole: bool = False) -> dict:
    """What the screen needs. `whole` adds the text as heard, which never changes."""
    data, state, segments = read(job)
    report = _read_json(folder_of(job.id) / "brief.json")
    if report:
        report["outdated"] = report.get("of") != review.fingerprint(segments, job.speakers)
    out = {
        "id": job.id, "rev": state["rev"], "title": title_of(job, state, segments), "title_by": state["title_by"],
        "speakers": job.speakers, "warnings": job.warnings, "vocabulary": vocabulary.known(state["vocabulary"]),
        "entries": state["entries"], "redo": len(state["redo"]), "doubts": review.doubts(job.id, data, state),
        "strangers": review.strangers(job.id, data, state), "strangers_sought": review.looks_for_strangers(data),
        "report": report, "report_job": _reports.get(job.id),
        "questions": (_read_json(folder_of(job.id) / "questions.json") or {}).get("items", []),
    }
    if whole:
        out.update({
            "filename": job.filename, "date": job.created_at.isoformat(), "language": job.detected_language,
            "duration": job.duration_s, "is_call": bool(job.mic_path),
            "older": [{"id": a.id, "pattern": a.pattern} for a in job.analyses if a.id],
            "segments": [{"start": s["start"], "end": s["end"], "speaker": s.get("speaker"),
                          "words": [[w["w"], w["s"], w["e"]] for w in s["words"]]} for s in data["segments"]],
        })
    return out


# --- library ---------------------------------------------------------------

_summaries: dict[str, tuple] = {}


def _summary(job: Job) -> dict:
    """The list is asked for every two seconds: a text is read again only if it changed."""
    folder = folder_of(job.id)
    state = review.load(folder)
    key = (state["rev"], vocabulary.stamp(state["vocabulary"]), (folder / "transcript.json").is_file())
    if _summaries.get(job.id, (None,))[0] != key:
        data, state, segments = read(job)
        _summaries[job.id] = (key, {"title": title_of(job, state, segments), "decisions": len(state["entries"]),
                                    "to_check": len(review.doubts(job.id, data, state))})
    return _summaries[job.id][1]


@router.get("/api/library")
def library():
    """Every recording with its true state, newest first."""
    out = []
    for job in sorted(jobs.values(), key=lambda j: j.created_at, reverse=True):
        item = {"id": job.id, "title": Path(job.filename).stem, "status": job.status.value, "error": job.error,
                "date": job.created_at.isoformat(), "duration": job.duration_s,
                "voices": len(job.speakers), "to_check": 0, "decisions": 0}
        if job.status in READY:
            try:
                item.update(_summary(job))
            except HTTPException as exc:
                item["error"] = exc.detail
        out.append(item)
    return out


@router.get("/api/jobs/{job_id}/review")
def get_review(job_id: str):
    return view(_job(job_id), whole=True)


class Step(BaseModel):
    rev: int
    op: str = "commit"
    entry: dict | None = None


@router.post("/api/jobs/{job_id}/review")
def post_review(job_id: str, step: Step):
    job = _job(job_id)
    if step.op not in ("commit", "undo", "redo"):
        raise HTTPException(400, "Opération inconnue")
    try:
        with editing(job):
            state = review.commit(job_id, folder_of(job_id), step.rev, step.op, step.entry)
            job.speakers = review.names(review.transcript(folder_of(job_id)), state)
            write_exports(job)
    except review.Stale:
        raise HTTPException(409, "Le texte a changé dans une autre fenêtre")
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))
    return view(job)


class Title(BaseModel):
    title: str


@router.patch("/api/jobs/{job_id}/title")
def set_title(job_id: str, body: Title):
    job = _job(job_id)
    title = " ".join(body.title.split())[:120]
    with editing(job):
        state = review.load(folder_of(job_id))
        # Emptied by hand: back to the proposed title.
        state["title"], state["title_by"] = title, "person" if title else "file"
        review.save(folder_of(job_id), state)
    return view(job)


def keep_title(job_id: str, title: str) -> None:
    """A proposed title never replaces one that a person wrote."""
    with review.lock(job_id):
        if job_id not in jobs:
            return
        state = review.load(folder_of(job_id))
        if title and state["title_by"] != "person":
            state["title"], state["title_by"] = title, "model"
            review.save(folder_of(job_id), state)


class Choice(BaseModel):
    vocabulary: str


@router.patch("/api/jobs/{job_id}/vocabulary")
def set_vocabulary(job_id: str, body: Choice):
    job = _job(job_id)
    try:
        vocabulary.load(body.vocabulary)
    except vocabulary.VocabularyError as exc:
        raise _bad(exc)
    with editing(job):
        state = review.load(folder_of(job_id))
        state["vocabulary"] = body.vocabulary
        review.save(folder_of(job_id), state)
    return view(job)


# --- sound -----------------------------------------------------------------

def _make_sound(job: Job) -> dict:
    folder = folder_of(job.id)
    made = sound.prepare(folder, Path(job.file_path), Path(job.mic_path) if job.mic_path else None)
    if job.id not in jobs:  # deleted meanwhile
        for name in ("listen.mp3", "sound.json"):
            (folder / name).unlink(missing_ok=True)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
        raise HTTPException(404, "Enregistrement introuvable")
    return made


def _prepare(job: Job) -> dict:
    try:
        return _make_sound(job)
    except FileNotFoundError:
        raise HTTPException(404, "Le son de cet enregistrement n'est plus sur le disque")
    except (RuntimeError, OSError) as exc:
        logger.exception("Could not prepare the sound of %s", job.id)
        raise HTTPException(500, f"Son illisible : {exc}")


@router.get("/api/jobs/{job_id}/sound")
def get_sound(job_id: str):
    return _prepare(_job(job_id))


@router.get("/api/jobs/{job_id}/audio")
def get_audio(job_id: str):
    job = _job(job_id)
    _prepare(job)
    return FileResponse(folder_of(job_id) / "listen.mp3", media_type="audio/mpeg")


# --- exports ---------------------------------------------------------------

def write_exports(job: Job) -> None:
    """TXT and SRT always hold the corrected text."""
    with review.lock(job.id):
        _write_exports(job)


def _write_exports(job: Job) -> None:
    from app.transcriber import ts
    if not job.json_path or not Path(job.json_path).is_file():
        return
    path = Path(job.json_path)
    data = review.transcript(path.parent, path.name)
    segments = review.project(data, review.load(path.parent))
    lines, titles = [], []
    for seg in segments:
        text = seg["text"].strip()
        if not text:
            continue
        label = seg.get("speaker")
        prefix = f"[{job.speakers.get(label) or label}] " if label else ""
        lines.append(f"{prefix}{text}\n")
        titles.append(f"{len(titles) + 1}\n{ts(seg['start'])} --> {ts(seg['end'])}\n{prefix}{text}\n\n")
    for target, content in ((job.transcript_path, lines), (job.srt_path, titles)):
        if target:
            draft = Path(f"{target}.part")
            draft.write_text("".join(content), encoding="utf-8")
            draft.replace(target)


@router.get("/api/jobs/{job_id}/markdown")
def markdown(job_id: str, lang: str = "fr"):
    """The report and the text, ready for a notes folder."""
    job = _job(job_id)
    _, state, segments = read(job)
    english = lang == "en"
    name, title = voice_name(job, english), title_of(job, state, segments)
    out = ["---", f"title: {json.dumps(title, ensure_ascii=False)}", f"date: {job.created_at:%Y-%m-%d}",
           f"duration: {brief.clock(job.duration_s)}", "---", "", f"# {title}", ""]
    report = _read_json(folder_of(job_id) / "brief.json")
    if report:
        heads = (("summary", "Summary"), ("decisions", "Decisions"), ("actions", "Actions"),
                 ("questions", "Open questions"), ("unsure", "To check")) if english else (
                 ("summary", "Résumé"), ("decisions", "Décisions"), ("actions", "Actions"),
                 ("questions", "Questions ouvertes"), ("unsure", "À vérifier"))
        for key, head in heads:
            if not report.get(key) and key == "unsure":
                continue
            out.append(f"## {head}\n")
            for item in report.get(key) or []:
                who = " · ".join(filter(None, (item.get("who"), item.get("when"))))
                at = brief.clock(segments[item["evidence"][0] - 1]["start"])
                out.append(f"- {item['text']}{f' ({who})' if who else ''} [{at}]")
            if not report.get(key):
                out.append("None" if english else "Aucune")
            out.append("")
    out.append("## Transcript\n" if english else "## Texte\n")
    for seg in segments:
        if seg["text"]:
            who = f"**{name(seg['speaker'])}** " if seg.get("speaker") else ""
            out.append(f"[{brief.clock(seg['start'])}] {who}{seg['text']}\n")
    return PlainTextResponse("\n".join(out), media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{job_id}.md"'})


# --- vocabularies ----------------------------------------------------------

@router.get("/api/vocabularies")
def list_vocabularies():
    return vocabulary.listing()


class VocabularyName(BaseModel):
    name: str


@router.post("/api/vocabularies", status_code=201)
def create_vocabulary(body: VocabularyName):
    try:
        return vocabulary.create(body.name)
    except vocabulary.VocabularyError as exc:
        raise _bad(exc)


@router.get("/api/vocabularies/{vocab_id}")
def get_vocabulary(vocab_id: str):
    try:
        return vocabulary.load(vocab_id)
    except vocabulary.VocabularyError as exc:
        raise _bad(exc)


@router.delete("/api/vocabularies/{vocab_id}")
def delete_vocabulary(vocab_id: str):
    try:
        vocabulary.delete(vocab_id)
    except vocabulary.VocabularyError as exc:
        raise _bad(exc)
    return {"deleted": True}


class TermChange(BaseModel):
    op: str  # learn | forget | unmute | import | preview
    term: str = ""
    heard: str | None = None
    text: str = ""


@router.post("/api/vocabularies/{vocab_id}/terms")
def change_terms(vocab_id: str, body: TermChange):
    try:
        if body.op == "learn":
            return vocabulary.learn(vocab_id, body.term, [body.heard] if body.heard else [])
        if body.op == "forget":
            return vocabulary.forget(vocab_id, body.term, body.heard)
        if body.op == "unmute":
            return vocabulary.unmute(vocab_id, body.term, body.heard or "")
        if body.op == "preview":
            return {"entries": vocabulary.parse(body.text)[:5000]}
        if body.op == "import":
            vocab, added = vocabulary.merge(vocab_id, vocabulary.parse(body.text)[:5000])
            return {**vocab, "added": added}
    except vocabulary.VocabularyError as exc:
        raise _bad(exc)
    raise HTTPException(400, "Opération inconnue")


# --- where the text may go -------------------------------------------------

def _settings_path() -> Path:
    return get_config().project_dir / "output" / "settings.json"


def settings() -> dict:
    stored = _read_json(_settings_path()) or {}
    return {"provider": stored.get("provider") if stored.get("provider") in ("ollama", "openrouter") else "ollama",
            "ollama_model": str(stored.get("ollama_model") or ""),
            "openrouter_model": str(stored.get("openrouter_model") or get_config().ai["openrouter"]["default_model"]),
            # The text never leaves the machine on its own: off until a person says so.
            "online_titles": stored.get("online_titles") is True}


async def installed_models() -> list[str] | None:
    """Models of the local Ollama, or None when it does not answer."""
    url = get_config().ai["ollama"]["url"].rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{url}/api/tags")
            resp.raise_for_status()
            names = [m.get("name", "") for m in resp.json().get("models", [])]
    except (httpx.HTTPError, ValueError):
        return None
    return [n for n in names if n and "embed" not in n]


def _pick(models: list[str], wanted: str) -> str:
    default = get_config().ai["ollama"]["default_model"]
    for name in (wanted, default):
        match = next((m for m in models if name and (m == name or m.split(":")[0] == name)), None)
        if match:
            return match
    return models[0] if models else ""


def ollama_is_here() -> bool:
    """OLLAMA_URL may name another computer: the text would then leave this one."""
    host = urlsplit(get_config().ai["ollama"]["url"]).hostname or ""
    return host in ("localhost", "::1", "0.0.0.0", "host.docker.internal", "ollama") or host.startswith("127.")


@router.get("/api/settings")
async def get_settings():
    current, models = settings(), await installed_models()
    current["ollama_model"] = _pick(models or [], current["ollama_model"])
    return {**current, "ollama": {"ok": models is not None, "models": models or [], "url": get_config().ai["ollama"]["url"],
                                    "local": ollama_is_here()},
            "openrouter": {"ok": bool(os.environ.get("OPENROUTER_API_KEY", "").strip())}}


@router.put("/api/settings")
async def put_settings(body: dict = Body(...)):
    current = settings()
    for key in current:
        if key in body and isinstance(body[key], type(current[key])):
            current[key] = body[key]
    vocabulary.write_json(_settings_path(), current)
    return await get_settings()


# --- report ----------------------------------------------------------------

class Order(BaseModel):
    provider: str
    question: str = ""


async def _provider(name: str) -> tuple[str, str]:
    """The chosen provider and its model, or a clear refusal. Never the other one."""
    if name == "ollama":
        models = await installed_models()
        if models is None:
            raise HTTPException(409, "Ollama ne répond pas. Lancez-le, puis réessayez.")
        if not models:
            raise HTTPException(409, "Ollama n'a aucun modèle. Lancez : ollama pull " + get_config().ai["ollama"]["default_model"])
        return name, _pick(models, settings()["ollama_model"])
    if name == "openrouter":
        if not os.environ.get("OPENROUTER_API_KEY", "").strip():
            raise HTTPException(409, "Aucune clé OpenRouter n'est configurée.")
        return name, settings()["openrouter_model"]
    raise HTTPException(400, "Fournisseur inconnu")


@router.post("/api/jobs/{job_id}/report", status_code=202)
async def start_report(job_id: str, order: Order):
    """Write the report, or answer one question. The caller names who reads the text."""
    job = _job(job_id)
    provider, model = await _provider(order.provider)
    if _reports.get(job_id, {}).get("running"):
        raise HTTPException(409, "Une demande est déjà en cours pour cet enregistrement")
    question = " ".join(order.question.split())[:500]
    _reports[job_id] = {"running": "question" if question else "report", "model": model, "error": None}
    spawn(_report(job, provider, model, question))
    return _reports[job_id]


async def _report(job: Job, provider: str, model: str, question: str) -> None:
    folder, config = folder_of(job.id), get_config()
    error = None
    try:
        _, _, segments = read(job)
        # Numbers must match the lines on screen: emptied lines keep theirs.
        language = job.detected_language or ""
        name = voice_name(job, language == "en")
        made = {"provider": provider, "local": provider == "ollama" and ollama_is_here(), "model": model, "at": datetime.now().isoformat(timespec="seconds"),
                "of": review.fingerprint(segments, job.speakers)}
        if question:
            answer = await brief.ask(question, segments, name, language, provider, model, config)
            if job.id in jobs:
                path = folder / "questions.json"
                items = (_read_json(path) or {}).get("items", [])
                vocabulary.write_json(path, {"items": [{**answer, **made}, *items][:50]})
        else:
            result = await brief.write(segments, name, language, provider, model, config)
            if job.id in jobs:
                vocabulary.write_json(folder / "brief.json", {**result, **made})
                keep_title(job.id, result["title"])
    except Exception as exc:
        logger.exception("Report failed for %s", job.id)
        error = getattr(exc, "detail", None) or str(exc) or type(exc).__name__
    _reports[job.id] = {"running": None, "error": error}
    if job.id not in jobs:
        forget(job.id)


async def after_transcription(job: Job) -> None:
    """Sound and title. Neither may spoil a good transcript."""
    try:
        await asyncio.to_thread(_make_sound, job)
    except Exception as exc:
        logger.warning("Sound not ready for %s, it will be tried again when opened: %s", job.id, exc)
    if job.id not in jobs:
        return
    try:
        chosen, models = settings(), await installed_models()
        if models and (ollama_is_here() or chosen["online_titles"]):
            provider, model = "ollama", _pick(models, chosen["ollama_model"])
        elif chosen["online_titles"] and os.environ.get("OPENROUTER_API_KEY", "").strip():
            provider, model = "openrouter", chosen["openrouter_model"]
        else:
            return  # the title made from the words of the conversation stays
        _, _, segments = read(job)
        if segments:
            keep_title(job.id, await brief.suggest_title(
                segments, voice_name(job), job.detected_language or "", provider, model, get_config()))
    except Exception as exc:
        logger.warning("No title proposed for %s: %s", job.id, exc)


def forget(job_id: str) -> None:
    _reports.pop(job_id, None)
    review.forget(job_id)
    vocabulary.forget_place(job_id)
    _summaries.pop(job_id, None)


# --- example ---------------------------------------------------------------

@router.post("/api/demo")
def open_demo():
    """A fictional conversation, already transcribed: no GPU, no key, nothing sent."""
    job_id = "demo00000000"
    if job_id not in jobs:
        folder = folder_of(job_id)
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        source = json.loads((DEMO_DIR / "demo.json").read_text(encoding="utf-8"))
        if not (_folder_has("boulangerie-exemple")):
            vocabulary.write_json(get_config().project_dir / "output" / "vocabularies" / "boulangerie-exemple.json",
                                  source["vocabulary"])
        data = source["transcript"]
        audio = DEMO_DIR / "conversation.mp3"
        job = Job(id=job_id, filename="Exemple.mp3", status=JobStatus.TRANSCRIBED, file_type="audio",
                  file_path=str(audio), duration_s=data["duration_s"], language="fr", detected_language="fr",
                  diarization_enabled=True, speakers=data["speakers"], json_path=str(folder / "transcript.json"),
                  transcript_path=str(folder / "transcript.txt"), srt_path=str(folder / "transcript.srt"))
        data.update(source=str(audio), date=job.created_at.isoformat(timespec="seconds"), job_id=job_id)
        state = review.empty("boulangerie-exemple", source["title"])
        state["title_by"] = "model"
        review.save(folder, state)
        segments = review.project(data, state)
        vocabulary.write_json(folder / "brief.json", {**source["brief"], "of": review.fingerprint(segments, job.speakers)})
        shutil.copyfile(audio, folder / "listen.mp3")
        vocabulary.write_json(folder / "sound.json", source["sound"])
        vocabulary.write_json(folder / "transcript.json", data)
        jobs[job_id] = job
        write_exports(job)
    return {"id": job_id}


def _folder_has(vocab_id: str) -> bool:
    return (get_config().project_dir / "output" / "vocabularies" / f"{vocab_id}.json").is_file()
