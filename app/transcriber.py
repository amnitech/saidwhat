"""Async transcription wrapper — WhisperX with faster-whisper fallback.

Pipeline: whisperx.load_model() → transcribe() → align() → DiarizationPipeline()
→ assign_word_speakers(). Falls back to faster-whisper if whisperx is unavailable.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from app.config import Config
from app.review import timed_words
from app.sound import CLEAN_MIC

logger = logging.getLogger(__name__)

AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".wma", ".aac"}
VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv", ".ts"}

# Module-level flags
_use_whisperx = True

# Singleton model holders
_whisper_model = None
_whisper_model_name: str | None = None

_diarization_pipeline = None
_diarization_model_name: str | None = None

# The model singletons above are shared and loaded lazily; running two
# transcriptions at once would race on them and exhaust VRAM. This lock makes
# transcription strictly one-at-a-time for every caller of transcribe_file
# (app.main additionally queues jobs so waiters don't hold pool threads).
_TRANSCRIBE_LOCK = threading.Lock()

# Languages selectable per job. "auto" lets Whisper detect the language.
SUPPORTED_LANGUAGES = ("fr", "en", "auto")

# Biases faster-whisper towards the right language/punctuation style.
_INITIAL_PROMPTS = {
    "fr": "Présentation technique en français.",
    "en": "Technical presentation in English.",
}


def resolve_language(language: str | None, config: Config) -> str:
    """Return the job language, falling back to the config default."""
    lang = (language or config.whisper.get("language") or "auto").lower()
    if lang not in SUPPORTED_LANGUAGES:
        raise ValueError(f"Unsupported language: {lang!r} (expected one of {SUPPORTED_LANGUAGES})")
    return lang


def ts(seconds: float) -> str:
    """Seconds -> SRT timestamp (HH:MM:SS,mmm)."""
    ms = int(seconds * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    sec, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


def _get_model(config: Config):
    """Load whisper model once, reuse on subsequent calls."""
    global _whisper_model, _whisper_model_name, _use_whisperx
    model_name = config.whisper["model"]
    if _whisper_model is not None and _whisper_model_name == model_name:
        return _whisper_model

    try:
        import whisperx
        _whisper_model = whisperx.load_model(
            model_name,
            device=config.whisper["device"],
            compute_type=config.whisper["compute_type"],
            # Language is chosen per job at transcribe() time, not at load time.
            language=None,
        )
        _use_whisperx = True
        logger.info("Loaded WhisperX model: %s", model_name)
    except ImportError:
        logger.warning("whisperx not available, falling back to faster-whisper")
        _use_whisperx = False
        from faster_whisper import WhisperModel
        _whisper_model = WhisperModel(
            model_name,
            device=config.whisper["device"],
            compute_type=config.whisper["compute_type"],
        )

    _whisper_model_name = model_name
    return _whisper_model


def _get_diarization_pipeline(config: Config):
    """Load diarization pipeline once, reuse on subsequent calls."""
    global _diarization_pipeline, _diarization_model_name

    diar_cfg = config.whisper.get("diarization", {})
    model_name = diar_cfg.get("model", "pyannote/speaker-diarization-community-1")

    if _diarization_pipeline is not None and _diarization_model_name == model_name:
        return _diarization_pipeline

    hf_token = os.environ.get("HF_TOKEN")
    if not hf_token:
        logger.warning("HF_TOKEN not set — diarization will be skipped")
        return None

    try:
        import whisperx
        # whisperx >=3.4 moved DiarizationPipeline under whisperx.diarize.
        DiarizationPipeline = getattr(whisperx, "DiarizationPipeline", None)
        if DiarizationPipeline is None:
            from whisperx.diarize import DiarizationPipeline  # type: ignore
        # whisperx >=3.4 renamed use_auth_token -> token.
        try:
            _diarization_pipeline = DiarizationPipeline(
                model_name=model_name,
                token=hf_token,
                device=config.whisper["device"],
            )
        except TypeError:
            _diarization_pipeline = DiarizationPipeline(
                model_name=model_name,
                use_auth_token=hf_token,
                device=config.whisper["device"],
            )
        _diarization_model_name = model_name
        logger.info("Loaded diarization pipeline: %s", model_name)
        return _diarization_pipeline
    except Exception:
        logger.exception("Failed to load diarization pipeline")
        return None


def extracted_wav(project_dir: Path, name: str) -> Path:
    return project_dir / "input" / "audio" / f"_extracted_{name}.wav"


def _extract_audio(video_path: Path, project_dir: Path, job_id: str | None = None) -> Path:
    """Extract audio from video via ffmpeg, returns path to temp WAV.

    The temp name uses the job id when available so two videos sharing a
    filename never clobber each other's extracted audio.
    """
    tmp_wav = extracted_wav(project_dir, job_id or video_path.stem)
    tmp_wav.parent.mkdir(parents=True, exist_ok=True)
    if tmp_wav.exists():
        tmp_wav.unlink()
    subprocess.run(
        ["ffmpeg", "-i", str(video_path), "-vn", "-acodec", "pcm_s16le",
         "-ar", "16000", "-ac", "1", str(tmp_wav), "-y", "-loglevel", "error"],
        check=True,
    )
    return tmp_wav


def _transcribe_sync(
    file_path: Path,
    config: Config,
    on_progress: Callable[[int, int, str], None] | None = None,
    on_stage: Callable[[str], None] | None = None,
    diarize: bool = False,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
    job_id: str | None = None,
    language: str | None = None,
    mic_path: Path | None = None,
) -> dict:
    """Synchronous transcription, runs in a thread pool. Whatever happens, the
    sound extracted from a video does not outlive the call."""
    others = (file_path, config, on_progress, on_stage, diarize,
              min_speakers, max_speakers, job_id, language)
    try:
        if mic_path is None:
            return _transcribe_audio(*others)
        # Each track is written apart: only the merged call may look finished.
        job_dir = config.project_dir / "output" / "jobs" / str(job_id)
        tracks = job_dir / "tracks"
        heard = _without_echo(mic_path, file_path, job_dir)
        mic = _transcribe_audio(heard, config, job_id=job_id, language=language, out_dir=tracks / "mic")
        call = _transcribe_audio(*others, out_dir=tracks / "call")
        meta = _merge_tracks(call, mic, mic_path, job_dir)
        logger.info("Echo removed from the microphone: %s", heard != mic_path)
        shutil.rmtree(tracks, ignore_errors=True)
        return meta
    finally:
        if {p.suffix.lower() for p in (file_path, mic_path) if p} & VIDEO_EXTS:
            extracted_wav(config.project_dir, job_id or file_path.stem).unlink(missing_ok=True)


def _without_echo(mic: Path, call: Path, job_dir: Path) -> Path:
    """On loudspeakers the microphone hears the call too. The recording is kept as
    it was: a copy is cleaned. Without it, the repeated text is still removed below."""
    clean = job_dir / CLEAN_MIC
    try:
        from app.echo import clean_track
        return clean if clean_track(mic, call, clean) else mic
    except Exception:  # noqa: BLE001 - a call must never be lost for its echo
        logger.exception("Echo removal failed, the microphone is used as recorded")
        clean.unlink(missing_ok=True)
        return mic


ME, OTHERS = "Moi", "Autres"


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


# A word that changes the meaning is never taken for a transcription slip.
_MEANING = set("ne pas non jamais plus rien sans si oui no not never without yes don doesn didn won can t".split())


def _is_echo(seg: dict, others: list[dict]) -> bool:
    """Without a headset the microphone also hears the call: the same words, in
    the same order, while they are being said. When in doubt, it is speech."""
    said = _words(seg["text"])
    heard = [w for o in others if o["end"] > seg["start"] and o["start"] < seg["end"] for w in _words(o["text"])]
    if len(said) < 4:
        return False
    blocks = difflib.SequenceMatcher(None, said, heard, autojunk=False).get_matching_blocks()
    found = {i for m in blocks for i in range(m.a, m.a + m.size)}
    extra = [w for i, w in enumerate(said) if i not in found]
    return len(extra) <= len(said) // 8 and not any(w in _MEANING or w.isdigit() for w in extra)


def _is_mute(path: str) -> bool:
    """Not a call where nobody spoke: a track that never carried any sound."""
    try:
        said = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn", "-af", "volumedetect",
                               "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr
    except FileNotFoundError:
        return False
    loudest = re.search(r"max_volume: (-?[\d.]+|-inf) dB", said)
    return bool(loudest) and float(loudest.group(1)) < -60


def _merge_tracks(call: dict, mic: dict, mic_path: Path, job_dir: Path) -> dict:
    """Interleave the two tracks of a recorded call and rewrite the outputs.
    The microphone is one known person: no model has to guess who that is."""
    others = [{**s, "speaker": s.get("speaker") or OTHERS} for s in call["segments"]]
    mine = [{**s, "speaker": ME} for s in mic["segments"]]
    kept = [s for s in mine if not _is_echo(s, others)]
    segments = sorted(others + kept, key=lambda s: (s["start"], s["end"]))
    for i, seg in enumerate(segments, 1):
        seg["id"] = i
    warnings = list(call["warnings"])
    if len(kept) < len(mine):
        warnings.append(f"{len(mine) - len(kept)} passage(s) du micro retiré(s) : ils répétaient "
                        "le son de l'appel. Un casque évite cet écho.")
    if not others:
        warnings.append("Le son du PC est resté muet pendant tout l'enregistrement : la voix des autres n'a pas été captée."
                        if _is_mute(call["source"]) else "Aucune parole dans le son du PC.")
    if not mine:
        warnings.append("Aucune parole dans le micro.")
    meta = {
        **call,
        "mic_source": str(mic_path),
        "duration_s": round(max((s["end"] for s in segments), default=0.0), 1),
        "transcription_time_s": round(call["transcription_time_s"] + mic["transcription_time_s"], 1),
        "segments_count": len(segments),
        "segments": segments,
        "speakers": {s["speaker"]: "" for s in segments},
        "warnings": warnings,
        **{f"{kind}_path": str(job_dir / f"transcript.{kind}") for kind in ("txt", "srt", "json")},
    }
    (job_dir / "analyses").mkdir(parents=True, exist_ok=True)
    with open(meta["txt_path"], "w", encoding="utf-8") as ftxt, \
         open(meta["srt_path"], "w", encoding="utf-8") as fsrt:
        for s in segments:
            line = f"[{s['speaker']}] {s['text']}\n"
            ftxt.write(line)
            fsrt.write(f"{s['id']}\n{ts(s['start'])} --> {ts(s['end'])}\n{line}\n")
    # The JSON is what makes the call exist: last, and in one move.
    draft = Path(meta["json_path"]).with_suffix(".tmp")
    draft.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    draft.replace(meta["json_path"])
    return meta


def _transcribe_audio(
    file_path: Path,
    config: Config,
    on_progress: Callable[[int, int, str], None] | None = None,
    on_stage: Callable[[str], None] | None = None,
    diarize: bool = False,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
    job_id: str | None = None,
    language: str | None = None,
    out_dir: Path | None = None,
) -> dict:
    project_dir = config.project_dir
    is_video = file_path.suffix.lower() in VIDEO_EXTS
    audio_path = _extract_audio(file_path, project_dir, job_id) if is_video else file_path

    model = _get_model(config)
    requested_lang = resolve_language(language, config)
    lang = None if requested_lang == "auto" else requested_lang

    stem = file_path.stem
    output_dir = project_dir / "output"
    # Each job lives in its own folder: output/jobs/{job_id}/
    # When job_id is missing (legacy callers), fall back to stem-based folder.
    job_dir = out_dir or output_dir / "jobs" / (job_id or stem)
    (job_dir / "analyses").mkdir(parents=True, exist_ok=True)

    txt_path = job_dir / "transcript.txt"
    srt_path = job_dir / "transcript.srt"
    json_path = job_dir / "transcript.json"

    t0 = time.time()
    speakers_found: dict[str, str] = {}
    warnings: list[str] = []

    if _use_whisperx:
        # ---- WhisperX pipeline ----
        import whisperx

        audio = whisperx.load_audio(str(audio_path))
        # The whisperx pipeline caches its tokenizer language after the first
        # call, so "auto" must detect explicitly or it would reuse the previous
        # job's language.
        if lang is None:
            lang = model.detect_language(audio)
        result = model.transcribe(audio, batch_size=16, language=lang)

        if on_progress:
            on_progress(0, 3, "Transcription terminée, alignement...")

        # Align
        if on_stage:
            on_stage("aligning")

        model_a, metadata = whisperx.load_align_model(
            language_code=result["language"], device=config.whisper["device"]
        )
        result = whisperx.align(
            result["segments"], model_a, metadata, audio,
            config.whisper["device"], return_char_alignments=False,
        )
        del model_a  # Free VRAM before diarization

        if on_progress:
            on_progress(1, 3, "Alignement terminé" + (", diarization..." if diarize else ""))

        # Diarize (optional)
        if diarize:
            if on_stage:
                on_stage("diarizing")

            pipeline = _get_diarization_pipeline(config)
            if pipeline is None:
                warnings.append(
                    "Locuteurs non détectés : aucun jeton Hugging Face (HF_TOKEN) n'est configuré."
                    if not os.environ.get("HF_TOKEN") else
                    "Locuteurs non détectés : le modèle n'a pas pu être chargé. Vérifiez que ses "
                    "conditions sont acceptées sur Hugging Face. Détail dans le journal du serveur."
                )
            else:
                try:
                    diarize_segments = pipeline(
                        audio,
                        min_speakers=min_speakers,
                        max_speakers=max_speakers,
                    )
                    result = whisperx.assign_word_speakers(diarize_segments, result)
                    # Collect unique speakers
                    for seg in result["segments"]:
                        spk = seg.get("speaker")
                        if spk and spk not in speakers_found:
                            speakers_found[spk] = ""
                    if not speakers_found:
                        warnings.append("Aucun locuteur trouvé dans cet enregistrement.")
                except Exception as exc:
                    logger.exception("Diarization failed, continuing without speaker labels")
                    warnings.append(f"Locuteurs non détectés : {str(exc) or type(exc).__name__}")

        # Write outputs
        segments_data = []
        with open(txt_path, "w", encoding="utf-8") as ftxt, \
             open(srt_path, "w", encoding="utf-8") as fsrt:
            for i, seg in enumerate(result["segments"], 1):
                text = seg["text"].strip()
                speaker = seg.get("speaker")
                prefix = f"[{speaker}] " if speaker else ""

                ftxt.write(f"{prefix}{text}\n")
                fsrt.write(f"{i}\n{ts(seg['start'])} --> {ts(seg['end'])}\n{prefix}{text}\n\n")
                segments_data.append({
                    "id": i,
                    "start": round(seg["start"], 3),
                    "end": round(seg["end"], 3),
                    "text": text,
                    "speaker": speaker,
                    "words": timed_words(seg, text),
                })

        if on_progress:
            on_progress(2, 3, "Écriture des fichiers terminée")

    else:
        # ---- Faster-whisper fallback (no diarization) ----
        prompt = _INITIAL_PROMPTS.get(requested_lang)
        if diarize:
            warnings.append("Locuteurs non détectés : whisperx n'est pas installé.")

        segments_gen, info = model.transcribe(
            str(audio_path),
            language=lang,
            vad_filter=config.whisper["vad_filter"],
            vad_parameters=dict(min_silence_duration_ms=500),
            beam_size=config.whisper["beam_size"],
            condition_on_previous_text=True,
            initial_prompt=prompt,
            word_timestamps=True,
        )

        estimated_total = max(1, int(info.duration / 7))
        segments_data = []
        with open(txt_path, "w", encoding="utf-8") as ftxt, \
             open(srt_path, "w", encoding="utf-8") as fsrt:
            for i, seg in enumerate(segments_gen, 1):
                text = seg.text.strip()
                ftxt.write(text + "\n")
                fsrt.write(f"{i}\n{ts(seg.start)} --> {ts(seg.end)}\n{text}\n\n")
                segments_data.append({
                    "id": i, "start": round(seg.start, 3),
                    "end": round(seg.end, 3), "text": text,
                    "words": timed_words({
                        "start": seg.start, "end": seg.end,
                        "words": [{"word": w.word, "start": w.start, "end": w.end}
                                  for w in getattr(seg, "words", None) or []],
                    }, text),
                })
                if on_progress:
                    on_progress(i, estimated_total, text)

    elapsed = time.time() - t0

    # Build metadata — use info from WhisperX result or faster-whisper info
    if _use_whisperx:
        # Compute audio duration from segment end times (WhisperX has no info.duration)
        audio_duration = max(s["end"] for s in segments_data) if segments_data else elapsed
        meta = {
            "source": str(file_path),
            "duration_s": round(audio_duration, 1),
            "language": result.get("language", lang or "unknown") if isinstance(result, dict) else (lang or "unknown"),
            "model": config.whisper["model"],
            "device": config.whisper["device"],
            "compute_type": config.whisper["compute_type"],
            "transcription_time_s": round(elapsed, 1),
            "segments_count": len(segments_data),
            "date": datetime.now().isoformat(timespec="seconds"),
            "requested_language": requested_lang,
            "diarization_enabled": diarize,
            "speakers": speakers_found,
            "segments": segments_data,
            "txt_path": str(txt_path),
            "srt_path": str(srt_path),
            "json_path": str(json_path),
        }
    else:
        meta = {
            "source": str(file_path),
            "duration_s": round(info.duration, 1),
            "language": info.language,
            "language_probability": round(info.language_probability, 3),
            "requested_language": requested_lang,
            "model": config.whisper["model"],
            "device": config.whisper["device"],
            "compute_type": config.whisper["compute_type"],
            "transcription_time_s": round(elapsed, 1),
            "segments_count": len(segments_data),
            "date": datetime.now().isoformat(timespec="seconds"),
            "diarization_enabled": False,
            "speakers": {},
            "segments": segments_data,
            "txt_path": str(txt_path),
            "srt_path": str(srt_path),
            "json_path": str(json_path),
        }

    meta["warnings"] = warnings
    if job_id:
        meta["job_id"] = job_id

    draft = Path(json_path).with_suffix(".tmp")
    draft.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    draft.replace(json_path)

    return meta


async def transcribe_file(
    file_path: Path,
    config: Config,
    on_progress: Callable[[int, int, str], None] | None = None,
    on_stage: Callable[[str], None] | None = None,
    diarize: bool = False,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
    job_id: str | None = None,
    language: str | None = None,
    mic_path: Path | None = None,
) -> dict:
    """Async wrapper — runs blocking transcription in a thread pool executor.

    Transcriptions are serialized by _TRANSCRIBE_LOCK (taken in the worker
    thread), so concurrent callers run one after another.
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None, _transcribe_exclusive, file_path, config, on_progress, on_stage,
        diarize, min_speakers, max_speakers, job_id, language, mic_path,
    )


def _transcribe_exclusive(*args) -> dict:
    """Run _transcribe_sync while holding the global transcription lock."""
    with _TRANSCRIBE_LOCK:
        return _transcribe_sync(*args)
