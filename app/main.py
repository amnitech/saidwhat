"""FastAPI application — saidwhat MVP backend.

Routes: upload, jobs, SSE streaming, analysis, patterns, profiles, config, downloads.
Serves the static dashboard at /.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
import yaml
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.analyzer import find_pattern, find_profile, run_analysis
from app.config import get_config
from app.models import (
    Analysis,
    AnalyzeRequest,
    Job,
    JobStatus,
    UploadResponse,
)
from app.patterns import Pattern
from app.profiles import Profile
from app import review, vocabulary, workspace
from app.store import jobs, spawn as _spawn
from app.transcriber import (
    AUDIO_EXTS, SUPPORTED_LANGUAGES, VIDEO_EXTS, extracted_wav, resolve_language, transcribe_file,
)

logger = logging.getLogger(__name__)

app = FastAPI(title="saidwhat")
app.include_router(workspace.router)


def _allowed_hosts() -> set[str]:
    """Host names this server answers to. SAIDWHAT_HOSTS adds more (comma list)."""
    extra = os.environ.get("SAIDWHAT_HOSTS", "")
    return {"localhost", "127.0.0.1", "::1"} | {h.strip().lower() for h in extra.split(",") if h.strip()}


@app.middleware("http")
async def _same_origin_only(request: Request, call_next):
    """The app has no login, so the browser's other tabs are the threat.

    The Host check stops DNS rebinding. The Origin check stops any other site
    from reading or deleting recordings: a browser always sends Origin on
    cross-site reads and writes, and it must be this very server.
    """
    host = request.headers.get("host", "").lower()
    try:
        hostname = urlsplit(f"//{host}").hostname
    except ValueError:
        hostname = None
    if hostname not in _allowed_hosts():
        return JSONResponse({"detail": "Hôte non autorisé. Voir SAIDWHAT_HOSTS dans le README."}, status_code=403)
    origin = request.headers.get("origin")
    if origin is not None and origin.lower() != f"{request.url.scheme}://{host}":
        return JSONResponse({"detail": "Origine non autorisée"}, status_code=403)
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        # Checked at each visit: after an update, never yesterday's screen on today's server.
        response.headers["Cache-Control"] = "no-cache"
    return response


# In-memory stores
job_events: dict[str, asyncio.Queue] = {}

# Transcription queue: one transcription at a time (GPU + shared model
# singletons in app.transcriber). Hard-coded concurrency of 1 on purpose.
# asyncio.Lock wakes waiters in FIFO order, so jobs run in arrival order.
_transcription_lock: asyncio.Lock | None = None
_transcription_lock_loop: asyncio.AbstractEventLoop | None = None
_transcriptions_in_flight = 0  # jobs waiting for or holding the lock


def _get_transcription_lock() -> asyncio.Lock:
    """Return the transcription lock for the running event loop.

    Created lazily (and recreated if the loop changes, e.g. across test
    clients) so it is never bound to a different/closed loop.
    """
    global _transcription_lock, _transcription_lock_loop
    loop = asyncio.get_running_loop()
    if _transcription_lock is None or _transcription_lock_loop is not loop:
        _transcription_lock = asyncio.Lock()
        _transcription_lock_loop = loop
    return _transcription_lock


# ---------------------------------------------------------------------------
# Persistence — reload jobs from disk on startup
# ---------------------------------------------------------------------------

def _derive_job_id(stem: str) -> str:
    """Stable 12-char id derived from a transcript filename stem.

    Only used by the legacy migration, for JSON outputs that predate the
    job_id field. New uploads get a random id from `_new_job_id`.
    """
    return hashlib.md5(stem.encode("utf-8")).hexdigest()[:12]


def _new_job_id(output_dir: Path) -> str:
    """Random 12-hex-char id for a new upload (same shape as legacy ids).

    Each upload is its own job, even when two files share a name, so the id
    must not be derived from the filename. Retries on the (astronomically
    unlikely) clash with an in-memory job or an existing output folder.
    """
    while True:
        job_id = uuid.uuid4().hex[:12]
        if job_id not in jobs and not (output_dir / "jobs" / job_id).exists():
            return job_id


_ANALYSIS_NAME_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2})_(?P<pattern>[^_]+)_(?P<profile>.+)$"
)


def _parse_analysis_filename(stem: str) -> dict | None:
    """Parse {ts}_{pattern}_{profile} stems from analysis files. Returns None
    if the filename doesn't match the expected layout."""
    m = _ANALYSIS_NAME_RE.match(stem)
    if not m:
        return None
    day, time = m.group("ts").split("T")
    pattern, profile = m.group("pattern"), m.group("profile")
    # Pattern names contain underscores, so the split is ambiguous: prefer the
    # longest installed pattern the name starts with.
    rest = f"{pattern}_{profile}"
    patterns_dir = get_config().project_dir / "patterns"
    known = [p.name for p in patterns_dir.iterdir() if p.is_dir()] if patterns_dir.is_dir() else []
    for name in sorted(known, key=len, reverse=True):
        if rest.startswith(name + "_"):
            pattern, profile = name, rest[len(name) + 1:]
            break
    return {
        "id": stem,
        "timestamp": f"{day} {time.replace('-', ':')}",
        "pattern": pattern,
        "profile": profile,
    }


def _read_analysis_meta(md: Path) -> dict:
    """Metadata of a stored analysis: its .json sidecar, else its file name."""
    meta = {"id": md.stem, "timestamp": "", "pattern": md.stem, "profile": ""}
    meta.update(_parse_analysis_filename(md.stem) or {})
    sidecar = md.with_suffix(".json")
    if sidecar.is_file():
        try:
            stored = json.loads(sidecar.read_text(encoding="utf-8"))
            meta.update({k: v for k, v in stored.items() if isinstance(v, str)})
        except (OSError, ValueError, AttributeError) as exc:
            logger.warning("Unreadable analysis metadata %s: %s", sidecar, exc)
    meta["id"] = md.stem
    return meta


def _stored_analyses(analyses_dir: Path) -> list[tuple[Path, dict]]:
    """Every stored analysis with its metadata, oldest first."""
    found = [(md, _read_analysis_meta(md)) for md in analyses_dir.glob("*.md")]
    return sorted(found, key=lambda item: (item[1].get("created") or item[1]["timestamp"], item[0].stem))


def _load_analyses_for_job(job_dir: Path) -> list[Analysis]:
    """List analyses inside output/jobs/{job_id}/analyses/.
    Oldest first, like the live list: the last one is the latest."""
    analyses_dir = job_dir / "analyses"
    if not analyses_dir.is_dir():
        return []
    out: list[Analysis] = []
    for md, meta in _stored_analyses(analyses_dir):
        try:
            content = md.read_text(encoding="utf-8")
        except Exception:
            content = ""
        out.append(Analysis(
            id=md.stem,
            pattern=meta["pattern"],
            profile=meta["profile"],
            status=meta.get("status", "done"),
            error=meta.get("error"),
            note=meta.get("note"),
            content=content,
            output_path=str(md),
        ))
    return out


def _migrate_legacy_outputs() -> None:
    """One-shot migration of the pre-existing flat layout into the per-job
    folder layout. Safe to call repeatedly: skips files already migrated.

    Old layout:
        output/{txt,srt,json}/{stem}.{ext}
        output/analysis/{job_id}_{pattern}.md

    New layout:
        output/jobs/{job_id}/transcript.{txt,srt,json}
        output/jobs/{job_id}/analyses/{ts}_{pattern}_{profile}.md
        output/legacy_analyses/{job_id}_{pattern}.md   (uuids non-recoverable)
    """
    config = get_config()
    output_dir = config.project_dir / "output"
    legacy_json = output_dir / "json"
    if legacy_json.is_dir():
        for json_path in sorted(legacy_json.glob("*.json")):
            stem = json_path.stem
            try:
                data = json.loads(json_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            job_id = data.get("job_id") or _derive_job_id(stem)
            job_dir = output_dir / "jobs" / job_id
            (job_dir / "analyses").mkdir(parents=True, exist_ok=True)
            new_json = job_dir / "transcript.json"
            new_txt = job_dir / "transcript.txt"
            new_srt = job_dir / "transcript.srt"

            old_txt = output_dir / "txt" / f"{stem}.txt"
            old_srt = output_dir / "srt" / f"{stem}.srt"

            if not new_json.exists():
                # Update path fields inside the JSON to point at the new layout.
                data["job_id"] = job_id
                data["txt_path"] = str(new_txt)
                data["srt_path"] = str(new_srt)
                data["json_path"] = str(new_json)
                new_json.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                try:
                    json_path.unlink()
                except OSError:
                    pass
            if old_txt.is_file() and not new_txt.exists():
                old_txt.replace(new_txt)
            if old_srt.is_file() and not new_srt.exists():
                old_srt.replace(new_srt)

    # Move orphan analyses (uuids that don't match any current job_id) into
    # output/legacy_analyses/ so the analysis/ folder isn't a dump.
    legacy_analysis = output_dir / "analysis"
    if legacy_analysis.is_dir():
        target = output_dir / "legacy_analyses"
        target.mkdir(parents=True, exist_ok=True)
        for md in list(legacy_analysis.glob("*.md")):
            dest = target / md.name
            if dest.exists():
                continue
            try:
                md.replace(dest)
            except OSError:
                pass
        # Remove the empty folder if applicable
        try:
            legacy_analysis.rmdir()
        except OSError:
            pass


def _remember(job: Job) -> None:
    """Keep what is needed to resume an unfinished transcription."""
    vocabulary.write_json(workspace.folder_of(job.id) / "job.json", json.loads(job.model_dump_json(exclude={"analyses"})))


def _resume_unfinished() -> None:
    """Recordings received but never transcribed: the server stopped meanwhile.
    Two tries, so that a file which kills the server does not do it forever."""
    for path in sorted((get_config().project_dir / "output" / "jobs").glob("*/job.json")):
        if path.parent.name in jobs:  # its text could be read
            continue
        try:
            job = Job.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("Skipping unreadable %s: %s", path, exc)
            continue
        if job.id != path.parent.name:
            continue
        jobs[job.id] = job
        if job.status == JobStatus.ERROR:
            continue
        if job.attempts >= 2 or not Path(job.file_path).is_file():
            job.status = JobStatus.ERROR
            job.error = "Transcription interrompue par un arrêt du serveur."
            _remember(job)
            continue
        job.status = JobStatus.QUEUED
        _spawn(_transcribe_job(job.id))


def _load_jobs_from_disk() -> None:
    """Populate `jobs` from output/jobs/*/transcript.json on startup so
    transcripts survive container restarts. Never overwrites an in-memory job."""
    config = get_config()
    output_dir = config.project_dir / "output"
    jobs_root = output_dir / "jobs"
    if not jobs_root.is_dir():
        return

    loaded = 0
    for job_dir in sorted(jobs_root.iterdir()):
        if not job_dir.is_dir():
            continue
        json_path = job_dir / "transcript.json"
        if not json_path.is_file():
            continue
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Skipping unreadable JSON %s: %s", json_path, exc)
            continue

        job_id = job_dir.name  # the folder decides: a copied JSON may name another job
        if job_id in jobs:
            continue

        source = data.get("source") or ""
        filename = Path(source).name if source else job_dir.name
        ext = Path(source).suffix.lower() if source else ""
        if ext in AUDIO_EXTS:
            file_type = "audio"
        elif ext in VIDEO_EXTS:
            file_type = "video"
        else:
            file_type = "audio"

        txt_path = str(job_dir / "transcript.txt")
        srt_path = str(job_dir / "transcript.srt")

        analyses = _load_analyses_for_job(job_dir)

        try:
            names = review.names(data, review.load(job_dir))
        except (OSError, ValueError) as exc:
            logger.error("Unreadable corrections in %s: %s", job_dir, exc)
            names = dict(data.get("speakers") or {})

        try:
            created_at = datetime.fromisoformat(data.get("date") or "")
        except (TypeError, ValueError):
            created_at = datetime.fromtimestamp(json_path.stat().st_mtime)

        job = Job(
            id=job_id,
            filename=filename,
            status=_settled_status(analyses),
            created_at=created_at,
            file_type=file_type,
            file_path=source,
            mic_path=data.get("mic_source") or "",
            duration_s=float(data.get("duration_s") or 0.0),
            transcript_path=txt_path,
            srt_path=srt_path,
            json_path=str(json_path),
            language=data.get("requested_language") or "auto",
            detected_language=data.get("language"),
            diarization_enabled=bool(data.get("diarization_enabled")),
            speakers=names,
            warnings=list(data.get("warnings") or []),
            analyses=analyses,
        )
        jobs[job_id] = job
        loaded += 1

    if loaded:
        logger.info("Loaded %d jobs from disk", loaded)


@app.on_event("startup")
async def _startup_load_jobs() -> None:
    try:
        _migrate_legacy_outputs()
        _load_jobs_from_disk()
        _resume_unfinished()
    except Exception:
        logger.exception("Failed to bootstrap jobs from disk on startup")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _push_event(
    job_id: str,
    event: dict,
    loop: asyncio.AbstractEventLoop | None = None,
) -> None:
    """Push an SSE event to the job's queue (thread-safe)."""
    queue = job_events.get(job_id)
    if not queue:
        return
    try:
        asyncio.get_running_loop()
        queue.put_nowait(event)
    except RuntimeError:
        # Called from a worker thread — schedule on the provided loop
        if loop is not None:
            loop.call_soon_threadsafe(queue.put_nowait, event)


# Seconds without events before an SSE stream is considered idle.
_SSE_IDLE_TIMEOUT_S = 300

# Statuses during which more events are still expected. A queued job can wait
# far longer than the idle timeout, so such streams get keepalives instead of
# being closed with a timeout event.
_ACTIVE_STATUSES = {
    JobStatus.UPLOADING,
    JobStatus.QUEUED,
    JobStatus.TRANSCRIBING,
    JobStatus.ALIGNING,
    JobStatus.DIARIZING,
    JobStatus.ANALYZING,
}


async def _sse_generator(job_id: str):
    """Async generator that reads from the job event queue and yields SSE lines."""
    queue = job_events.setdefault(job_id, asyncio.Queue())
    while True:
        try:
            event = await asyncio.wait_for(queue.get(), timeout=_SSE_IDLE_TIMEOUT_S)
        except asyncio.TimeoutError:
            job = jobs.get(job_id)
            if job is not None and job.status in _ACTIVE_STATUSES:
                # SSE comment line: ignored by EventSource, keeps it open.
                yield ": keepalive\n\n"
                continue
            yield f"data: {json.dumps({'type': 'timeout'})}\n\n"
            return
        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        if event.get("type") in ("transcription_error", "analysis_done", "error"):
            return


# ---------------------------------------------------------------------------
# Background tasks
# ---------------------------------------------------------------------------

async def _transcribe_job(job_id: str) -> None:
    """Background task: wait for the transcription slot, then transcribe.

    Only one transcription runs at a time. A job that arrives while another
    is waiting or running is marked `queued` (and an SSE status event is
    pushed) until its turn comes.
    """
    global _transcriptions_in_flight
    job = jobs.get(job_id)
    if job is None:
        return
    lock = _get_transcription_lock()
    if _transcriptions_in_flight > 0:
        job.status = JobStatus.QUEUED
        _push_event(job_id, {"type": "status", "status": "queued"})
    _transcriptions_in_flight += 1
    try:
        async with lock:
            if job_id not in jobs:
                # Deleted (DELETE /api/jobs/{id}) while waiting in the queue.
                logger.info("Skipping transcription of deleted job %s", job_id)
                _pending_deletions.pop(job_id, None)
                return
            await _run_transcription(job_id)
    finally:
        _transcriptions_in_flight -= 1


async def _run_transcription(job_id: str) -> None:
    """Transcribe one job. Caller must hold the transcription lock."""
    job = jobs[job_id]
    job.status = JobStatus.TRANSCRIBING
    job.attempts += 1
    _remember(job)
    _push_event(job_id, {"type": "status", "status": "transcribing"})

    config = get_config()
    loop = asyncio.get_running_loop()

    def on_progress(seg_idx: int, total_est: int, text: str) -> None:
        _push_event(job_id, {
            "type": "transcription_progress",
            "segment": seg_idx,
            "total_estimate": total_est,
            "text": text,
        }, loop=loop)

    def on_stage(stage: str) -> None:
        job.status = JobStatus(stage)
        _push_event(job_id, {"type": "status", "status": stage}, loop=loop)

    try:
        meta = await transcribe_file(
            Path(job.file_path), config, on_progress, on_stage,
            diarize=job.diarization_enabled,
            min_speakers=job.min_speakers,
            max_speakers=job.max_speakers,
            job_id=job.id,
            language=job.language,
            **({"mic_path": Path(job.mic_path)} if job.mic_path else {}),
        )
        if job_id not in jobs:
            _finish_deletion(job)  # deleted while it was running
            return
        job.status = JobStatus.TRANSCRIBED
        job.warnings = meta.get("warnings", [])
        job.detected_language = meta.get("language")
        job.duration_s = meta["duration_s"]
        job.transcript_path = meta["txt_path"]
        job.srt_path = meta["srt_path"]
        job.json_path = meta["json_path"]
        job.speakers = meta.get("speakers", {})
        _spawn(workspace.after_transcription(job))
        _push_event(job_id, {
            "type": "transcription_done",
            "duration_s": meta["duration_s"],
            "segments_count": meta["segments_count"],
            "language": meta.get("language"),
            "speakers": meta.get("speakers", {}),
        })
    except Exception as exc:
        logger.exception("Transcription failed for job %s", job_id)
        if job_id not in jobs:
            _finish_deletion(job)
            return
        job.status = JobStatus.ERROR
        job.error = str(exc) or type(exc).__name__
        _remember(job)
        _push_event(job_id, {"type": "transcription_error", "error": str(exc)})


def _store_analysis(job_id: str, analysis: Analysis, text: str) -> None:
    """Write an analysis and its metadata sidecar in the job's own folder."""
    output_dir = get_config().project_dir / "output" / "jobs" / job_id / "analyses"
    output_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    analysis_id = f"{now:%Y-%m-%dT%H-%M-%S}_{analysis.pattern}_{analysis.profile}_{uuid.uuid4().hex[:6]}"
    output_path = output_dir / f"{analysis_id}.md"
    meta = {
        "pattern": analysis.pattern, "profile": analysis.profile, "status": analysis.status,
        "timestamp": f"{now:%Y-%m-%d %H:%M:%S}", "created": f"{now:%Y-%m-%d %H:%M:%S.%f}", "error": analysis.error, "note": analysis.note,
    }
    output_path.with_suffix(".json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    # The text comes last and in one move: a full disk must not leave a cut
    # answer behind without the metadata that says it is cut.
    draft = output_path.with_suffix(".tmp")
    try:
        draft.write_text(text, encoding="utf-8")
        draft.replace(output_path)
    except OSError:
        draft.unlink(missing_ok=True)
        output_path.with_suffix(".json").unlink(missing_ok=True)
        raise
    analysis.id, analysis.output_path = analysis_id, str(output_path)


def _settled_status(analyses: list[Analysis]) -> JobStatus:
    """Status of a transcribed job when no analysis is running."""
    return JobStatus.DONE if any(a.status == "done" for a in analyses) else JobStatus.TRANSCRIBED


async def _analyze_job(
    job_id: str, pattern: str, profile: str, angle_override: str | None
) -> None:
    """Background task: run analysis and stream results.

    A failed analysis is a failed analysis: the transcript is still good, so
    the job itself goes back to a usable status. Text received before a
    failure is kept, stored as `incomplete`.
    """
    job = jobs[job_id]
    job.status = JobStatus.ANALYZING
    analysis = Analysis(pattern=pattern, profile=(profile or "default").strip() or "default", status="running")
    job.analyses.append(analysis)
    _push_event(job_id, {"type": "status", "status": "analyzing"})

    config = get_config()
    collected: list[str] = []
    try:
        transcript = Path(job.transcript_path).read_text(encoding="utf-8")
        async for event in run_analysis(
            pattern, profile, transcript, angle_override, config,
            speakers=job.speakers if job.diarization_enabled else None,
        ):
            if event["type"] == "chunk":
                collected.append(event["text"])
                _push_event(job_id, {"type": "analysis_chunk", "text": event["text"]})
            elif event["type"] == "warning":
                analysis.note = event["message"]
                _push_event(job_id, {"type": "analysis_warning", "message": event["message"]})
            elif event["type"] == "done":
                break
        analysis.status = "done"
    except Exception as exc:
        logger.exception("Analysis failed for job %s", job_id)
        analysis.status = "incomplete" if collected else "error"
        analysis.error = str(exc) or type(exc).__name__

    if job_id not in jobs:
        _finish_deletion(job)
        return  # deleted meanwhile: write nothing back
    analysis.content = "".join(collected)
    if collected:
        try:
            _store_analysis(job_id, analysis, analysis.content)
        except Exception as exc:
            logger.exception("Could not store analysis for job %s", job_id)
            analysis.status, analysis.error = "error", f"Analyse non enregistrée : {exc}"
    job.status = _settled_status(job.analyses)
    if analysis.status == "done":
        _push_event(job_id, {"type": "analysis_done", "output_path": analysis.output_path})
    else:
        _push_event(job_id, {"type": "error", "error": analysis.error})


# ---------------------------------------------------------------------------
# API Routes
# ---------------------------------------------------------------------------

@app.post("/api/upload", response_model=UploadResponse)
async def upload_file(
    file: UploadFile = File(...),
    mic: UploadFile | None = File(default=None, description="Second track of a recorded call: the microphone"),
    diarize: bool = Query(default=True),
    min_speakers: int | None = Query(default=None, ge=1, le=20),
    max_speakers: int | None = Query(default=None, ge=1, le=20),
    language: str | None = Query(
        default=None,
        description="Transcription language: fr | en | auto (default: whisper.language from config)",
    ),
    vocab: str = Query(default=vocabulary.DEFAULT, alias="vocabulary"),
    # In the body, not in the address: addresses end up in the server's log.
    names: str = Form(default="", max_length=2000, description="Terms to add to the vocabulary, one per line"),
):
    """Accept audio/video file upload, start transcription."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Nom de fichier manquant")

    try:
        job_language = resolve_language(language, get_config())
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Langue non supportée: {language}. Valeurs acceptées: {', '.join(SUPPORTED_LANGUAGES)}",
        )

    try:
        vocabulary.load(vocab)
    except vocabulary.VocabularyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    ext = Path(file.filename).suffix.lower()
    if ext in AUDIO_EXTS:
        file_type = "audio"
    elif ext in VIDEO_EXTS:
        file_type = "video"
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Type de fichier non supporté: {ext}. "
                   f"Formats acceptés: {', '.join(sorted(AUDIO_EXTS | VIDEO_EXTS))}",
        )

    config = get_config()
    input_dir = config.project_dir / "input" / file_type
    input_dir.mkdir(parents=True, exist_ok=True)

    MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB

    safe_name = Path(file.filename).name
    if not safe_name:
        raise HTTPException(status_code=400, detail="Nom de fichier invalide")
    # Every upload is a distinct job with its own input folder, so two files
    # sharing a name never overwrite each other's input or outputs. The
    # original basename is kept so the displayed filename (also derived from
    # the stored path when reloading jobs from disk) stays the original one.
    job_id = _new_job_id(config.project_dir / "output")
    job_input_dir = input_dir / job_id
    job_input_dir.mkdir(parents=True, exist_ok=False)
    if safe_name.startswith(MIC_STEM):
        safe_name = f"audio{safe_name}"  # that name is taken by the second track
    file_path = job_input_dir / safe_name
    mic_path = job_input_dir / f"{MIC_STEM}.{'mp4' if (mic.filename or '').endswith('.mp4') else 'webm'}" if mic else None
    total = 0
    for source, target in ((file, file_path), (mic, mic_path)):
        if source is None:
            continue
        with open(target, "wb") as f:
            while chunk := await source.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    f.close()
                    shutil.rmtree(job_input_dir, ignore_errors=True)
                    raise HTTPException(status_code=413, detail="Fichier trop volumineux (max 2 Go)")
                f.write(chunk)

    job = Job(
        id=job_id,
        filename=file.filename,
        status=JobStatus.UPLOADING,
        file_type=file_type,
        file_path=str(file_path),
        mic_path=str(mic_path or ""),
        language=job_language,
        diarization_enabled=diarize,
        min_speakers=min_speakers,
        max_speakers=max_speakers,
    )
    if names.strip():
        vocabulary.merge(vocab, vocabulary.parse(names.replace(",", "\n")))
    folder = workspace.folder_of(job_id)
    review.save(folder, review.empty(vocab))
    # On disk before we answer: a restart finds it and carries on.
    _remember(job)
    jobs[job_id] = job
    job_events[job_id] = asyncio.Queue()

    _spawn(_transcribe_job(job_id))

    return UploadResponse(job_id=job_id, filename=file.filename, status="uploading")


@app.post("/api/jobs/{job_id}/retry", status_code=202)
async def retry_job(job_id: str):
    """Transcribe again a recording that failed."""
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job introuvable")
    if job.status != JobStatus.ERROR:
        raise HTTPException(status_code=409, detail="Seule une transcription en échec se relance")
    if not Path(job.file_path).is_file():
        raise HTTPException(status_code=404, detail="Le son de cet enregistrement n'est plus sur le disque")
    job.status, job.error, job.attempts = JobStatus.QUEUED, None, 0
    _remember(job)
    _spawn(_transcribe_job(job_id))
    return {"status": job.status}


@app.get("/api/jobs")
async def list_jobs():
    """Return all jobs."""
    return list(jobs.values())


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    """Return a single job."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")
    return jobs[job_id]


@app.delete("/api/jobs/{job_id}")
async def delete_job(
    job_id: str,
    delete_files: bool = Query(default=False),
    delete_audio: bool = Query(default=False),
):
    """Remove a job from memory.

    delete_files also removes output/jobs/{job_id}/ (transcripts + analyses).
    delete_audio also removes the uploaded copy of the recording. `failed`
    lists what is still on disk, `kept` a recording that was not imported by
    the app and may be the user's only original.
    """
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")

    with review.lock(job_id):  # not while a correction is being written
        job = jobs.pop(job_id)
        job_events.pop(job_id, None)
        _pending_deletions[job_id] = (delete_files, delete_audio)
        removed, failed, kept = _delete_job_files(job)
    workspace.forget(job_id)
    if job.status not in _ACTIVE_STATUSES:
        _pending_deletions.pop(job_id, None)
    return {"deleted": not failed, "job_id": job_id, "files_removed": removed, "failed": failed, "kept": kept}


# Choices made when deleting a job that was still running: its files are
# removed again once the work stops, since it may have written new ones.
_pending_deletions: dict[str, tuple[bool, bool]] = {}


MIC_STEM = "_micro"


def _delete_job_files(job: Job) -> tuple[list[str], list[str], list[str]]:
    """Delete what the user asked for. Returns (removed, still on disk, kept)."""
    delete_files, delete_audio = _pending_deletions.get(job.id, (False, False))
    root = get_config().project_dir
    targets: list[Path] = []
    kept: list[str] = []
    folder = root / "output" / "jobs" / job.id
    if delete_files and folder.is_dir():
        targets = [p for p in folder.rglob("*") if p.is_file()] + [folder]
        shutil.rmtree(folder, ignore_errors=True)
    if delete_audio:
        for name in ("listen.mp3", "sound.json", "micro.flac", "draft.micro.flac"):  # the copies made for listening
            if (folder / name).is_file():
                targets.append(folder / name)
                (folder / name).unlink(missing_ok=True)
        source = Path(job.file_path)
        copy = root / "input" / job.file_type / job.id / source.name
        copies = [copy, *copy.parent.glob(f"{MIC_STEM}.*")]
        if source.parent.name == job.id:
            targets += [c for c in copies if c.is_file()]
        elif source.is_file():
            kept.append(str(source))
        wav = extracted_wav(root, job.id)
        if wav.is_file():
            targets.append(wav)
        for path in {*copies, wav} & set(targets):
            try:
                path.unlink()
            except OSError as exc:
                logger.warning("Could not delete %s: %s", path, exc)
        try:
            copy.parent.rmdir()  # only if nothing else is in it
        except OSError:
            pass
    removed = [str(p) for p in targets if p != folder and not p.exists()]
    failed = [str(p) for p in targets if p.exists()]
    if failed:
        logger.error("Could not delete: %s", failed)
    return removed, failed, kept


def _finish_deletion(job: Job) -> None:
    _delete_job_files(job)
    _pending_deletions.pop(job.id, None)


@app.get("/api/jobs/{job_id}/stream")
async def stream_job(job_id: str):
    """SSE endpoint for job events."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")
    return StreamingResponse(
        _sse_generator(job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.patch("/api/jobs/{job_id}/speakers")
async def rename_speakers(job_id: str, speakers: dict[str, str] = Body(...)):
    """Rename speaker labels and rewrite output files."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")
    job = jobs[job_id]
    if job.status not in (JobStatus.TRANSCRIBED, JobStatus.DONE):
        raise HTTPException(status_code=400, detail="Job pas encore transcrit")

    try:
        with workspace.editing(job):
            folder = workspace.folder_of(job_id)
            state = review.commit(job_id, folder, review.load(folder)["rev"], "commit", {"names": speakers})
            job.speakers = review.names(review.transcript(folder), state)
            workspace.write_exports(job)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except OSError as exc:
        logger.exception("Failed to rewrite outputs for job %s", job_id)
        raise HTTPException(status_code=500, detail=f"Erreur lors de la réécriture: {exc}")

    return {"status": "ok", "speakers": job.speakers}


@app.post("/api/jobs/{job_id}/analyze", status_code=202)
async def analyze_job(job_id: str, request: AnalyzeRequest):
    """Start analysis on a transcribed job."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")
    job = jobs[job_id]
    if job.status not in (JobStatus.TRANSCRIBED, JobStatus.DONE):
        raise HTTPException(
            status_code=400,
            detail=f"Job pas encore transcrit (status: {job.status.value})",
        )
    if not job.transcript_path:
        raise HTTPException(status_code=400, detail="Transcript introuvable")

    try:
        find_pattern(request.pattern, get_config())
        if request.profile and request.profile.strip():
            find_profile(request.profile, get_config())
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    job.status = JobStatus.ANALYZING  # now, so a double click is refused
    _spawn(
        _analyze_job(job_id, request.pattern, request.profile, request.angle_override)
    )
    return {"status": "analyzing", "job_id": job_id, "pattern": request.pattern}


@app.get("/api/providers")
async def list_providers():
    """Can each analysis provider answer right now? Asked before the click."""
    config = get_config()
    has_key = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
    url = config.ai["ollama"]["url"].rstrip("/")
    models: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{url}/api/tags")
            resp.raise_for_status()
            models = [m.get("name", "") for m in resp.json().get("models", [])]
            ollama_ok = True
    except (httpx.HTTPError, ValueError):
        ollama_ok = False
    return {
        "default": config.ai["default_provider"],
        "openrouter": {"ok": has_key},
        "ollama": {"ok": ollama_ok, "url": url, "models": models},
    }


@app.get("/api/patterns")
async def list_patterns():
    """List all available patterns."""
    config = get_config()
    patterns_dir = config.project_dir / "patterns"
    result = []
    if patterns_dir.is_dir():
        for p in sorted(patterns_dir.iterdir()):
            if p.is_dir() and (p / "system.md").is_file():
                try:
                    pat = Pattern.load(p)
                    result.append({
                        "name": pat.name,
                        "description": pat.description,
                        "provider": pat.provider,
                        "model": pat.model,
                        "requires_profile": pat.requires_profile,
                    })
                except Exception as exc:
                    logger.warning("Failed to load pattern %s: %s", p.name, exc)
    return result


SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class ProfileCreate(BaseModel):
    slug: str = Field(..., description="Filename slug (a-z, 0-9, -)")
    name: str
    description: str = ""
    identity: str = ""
    vision: str = ""
    default_angle: str = ""
    output_guidance: str = ""


@app.get("/api/profiles")
async def list_profiles():
    """List all available profiles."""
    config = get_config()
    profiles_dir = config.project_dir / "profiles"
    result = []
    if profiles_dir.is_dir():
        for p in sorted(profiles_dir.iterdir()):
            if p.is_file() and p.suffix in (".yaml", ".yml"):
                try:
                    prof = Profile.load(p)
                    result.append({
                        "slug": p.stem,
                        "name": prof.name,
                        "description": prof.description,
                    })
                except Exception as exc:
                    logger.warning("Failed to load profile %s: %s", p.name, exc)
    return result


@app.get("/api/profiles/template")
async def profile_template():
    """Return an empty profile template with field hints."""
    return {
        "slug": "",
        "name": "",
        "description": "",
        "identity": "",
        "vision": "",
        "default_angle": "",
        "output_guidance": "",
        "hints": {
            "slug": "Identifiant de fichier : a-z, 0-9, tirets. Ex: mon-profil",
            "name": "Nom lisible affiché dans l'UI",
            "description": "1-2 phrases — qui est cet utilisateur, dans quel contexte",
            "identity": "Je suis [métier/fonction]...",
            "vision": "Le projet ou la mission portée (peut rester vide)",
            "default_angle": "POV par défaut que Claude doit adopter",
            "output_guidance": "Longueur, ton, structure attendus",
        },
    }


@app.post("/api/profiles", status_code=201)
async def create_profile(payload: ProfileCreate):
    """Create a new profile YAML from structured fields."""
    config = get_config()
    profiles_dir = config.project_dir / "profiles"

    slug = payload.slug.strip().lower()
    if not SLUG_RE.match(slug):
        raise HTTPException(
            status_code=400,
            detail="Slug invalide : a-z, 0-9, tirets uniquement (2-63 caractères).",
        )
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Le champ 'name' est requis.")

    target = profiles_dir / f"{slug}.yaml"
    if target.exists():
        raise HTTPException(status_code=409, detail=f"Le profil '{slug}' existe déjà.")

    data = {
        "name": payload.name.strip(),
        "description": payload.description.strip(),
        "identity": payload.identity.strip(),
        "vision": payload.vision.strip(),
        "default_angle": payload.default_angle.strip(),
        "reference_docs": [],
        "output_guidance": payload.output_guidance.strip(),
    }

    profiles_dir.mkdir(parents=True, exist_ok=True)
    target.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False),
        encoding="utf-8",
    )

    return {"slug": slug, "name": data["name"], "description": data["description"]}


@app.get("/api/config")
async def get_config_route():
    """Return current config (read-only, safe fields)."""
    config = get_config()
    return {
        "whisper": config.whisper,
        "patterns": config.patterns,
        "profiles": config.profiles,
        "server": config.server,
        "ai": {
            "default_provider": config.ai["default_provider"],
            "ollama": {"url": config.ai["ollama"]["url"], "default_model": config.ai["ollama"]["default_model"]},
        },
    }


@app.get("/api/jobs/{job_id}/download/{file_type}")
async def download_transcript(job_id: str, file_type: str):
    """Serve a transcript file (txt|srt|json) for a given job."""
    # Validate the type against the allow-list before anything else so a bad
    # type is always a 400, whether or not the job exists.
    if file_type not in {"txt", "srt", "json"}:
        raise HTTPException(status_code=400, detail="Type invalide (txt|srt|json)")
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")
    job = jobs[job_id]
    config = get_config()
    job_dir = (config.project_dir / "output" / "jobs" / job_id).resolve()
    file_path = (job_dir / f"transcript.{file_type}").resolve()
    if not str(file_path).startswith(str(job_dir) + "/"):
        raise HTTPException(status_code=400, detail="Chemin invalide")
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    download_name = f"{Path(job.filename).stem or job_id}.{file_type}"
    if file_type == "json":  # as heard, with the names given since
        data = json.loads(file_path.read_text(encoding="utf-8"))
        return JSONResponse({**data, "speakers": job.speakers or data.get("speakers", {})},
                            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(download_name)}"})
    workspace.write_exports(job)  # a stop may have come between a decision and its export
    return FileResponse(
        path=str(file_path),
        filename=download_name,
        media_type="application/octet-stream",
    )


@app.get("/api/jobs/{job_id}/analyses")
async def list_job_analyses(job_id: str):
    """List analyses for a job (most recent first), without their content."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")
    config = get_config()
    job_dir = config.project_dir / "output" / "jobs" / job_id
    analyses_dir = job_dir / "analyses"
    if not analyses_dir.is_dir():
        return []
    out = []
    for md, meta in reversed(_stored_analyses(analyses_dir)):
        entry = {k: meta[k] for k in ("id", "pattern", "profile", "timestamp")}
        entry["status"] = meta.get("status", "done")
        try:
            preview = md.read_text(encoding="utf-8")[:200]
        except Exception:
            preview = ""
        entry["preview"] = preview
        entry["size"] = md.stat().st_size
        out.append(entry)
    return out


@app.get("/api/jobs/{job_id}/analyses/{analysis_id}")
async def get_job_analysis(job_id: str, analysis_id: str, download: bool = Query(default=False)):
    """Return the content of a stored analysis. download=true forces a file
    attachment with a sensible name."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")
    # Sanity-check the id: the on-disk filename is exactly analysis_id + ".md".
    if "/" in analysis_id or analysis_id.startswith("."):
        raise HTTPException(status_code=400, detail="Analysis id invalide")
    config = get_config()
    job_dir = (config.project_dir / "output" / "jobs" / job_id).resolve()
    analyses_dir = (job_dir / "analyses").resolve()
    file_path = (analyses_dir / f"{analysis_id}.md").resolve()
    if not str(file_path).startswith(str(analyses_dir) + "/"):
        raise HTTPException(status_code=400, detail="Chemin invalide")
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Analyse introuvable")
    if download:
        return FileResponse(
            path=str(file_path),
            filename=f"{analysis_id}.md",
            media_type="text/markdown",
        )
    return {
        "id": analysis_id,
        "content": file_path.read_text(encoding="utf-8"),
    }


@app.delete("/api/jobs/{job_id}/analyses/{analysis_id}")
async def delete_job_analysis(job_id: str, analysis_id: str):
    """Remove a single stored analysis from disk."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job introuvable")
    if "/" in analysis_id or analysis_id.startswith("."):
        raise HTTPException(status_code=400, detail="Analysis id invalide")
    config = get_config()
    job_dir = (config.project_dir / "output" / "jobs" / job_id).resolve()
    analyses_dir = (job_dir / "analyses").resolve()
    file_path = (analyses_dir / f"{analysis_id}.md").resolve()
    if not str(file_path).startswith(str(analyses_dir) + "/"):
        raise HTTPException(status_code=400, detail="Chemin invalide")
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Analyse introuvable")
    file_path.unlink()
    file_path.with_suffix(".json").unlink(missing_ok=True)
    # Refresh in-memory analyses list to stay in sync
    job = jobs[job_id]
    job.analyses = [a for a in job.analyses if a.id != analysis_id]
    if job.status not in _ACTIVE_STATUSES:
        job.status = _settled_status(job.analyses)
    return {"deleted": True, "analysis_id": analysis_id}


# ---------------------------------------------------------------------------
# Static files + index fallback
# ---------------------------------------------------------------------------

@app.get("/")
async def index():
    """Serve the dashboard."""
    config = get_config()
    index_path = config.project_dir / "app" / "static" / "index.html"
    if not index_path.is_file():
        raise HTTPException(status_code=404, detail="Dashboard introuvable")
    return FileResponse(str(index_path), media_type="text/html")


# Mount static files LAST (catch-all)
_static_dir = Path(__file__).resolve().parent / "static"
if _static_dir.is_dir():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")
