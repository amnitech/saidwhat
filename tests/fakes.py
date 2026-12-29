"""A fake speech engine: the file name decides what happens."""
import asyncio
import json
from pathlib import Path


def fake_transcriber(root: Path):
    async def transcribe(path, config, on_progress=None, on_stage=None, **kw):
        name = Path(path).name
        if "slow" in name:
            await asyncio.sleep(1.5)
        if "broken" in name:
            raise RuntimeError("CUDA out of memory")
        job_id, folder = kw["job_id"], root / "output" / "jobs" / kw["job_id"]
        (folder / "analyses").mkdir(parents=True, exist_ok=True)
        paths = {k: str(folder / f"transcript.{k}") for k in ("txt", "srt", "json")}
        text = f"Words of {name}"
        speakers = {} if "nospeaker" in name else {"SPEAKER_00": ""}
        prefix = "[SPEAKER_00] " if speakers else ""
        Path(paths["txt"]).write_text(f"{prefix}{text}\n", encoding="utf-8")
        Path(paths["srt"]).write_text(f"1\n00:00:00,000 --> 00:00:02,000\n{prefix}{text}\n", encoding="utf-8")
        if kw.get("mic_path"):
            Path(paths["txt"]).write_text(f"[Autres] {text}\n[Moi] {Path(kw['mic_path']).stat().st_size} bytes\n", encoding="utf-8")
        segments = [{"id": 1, "start": 0, "end": 2, "text": text, "speaker": "SPEAKER_00" if speakers else None}]
        if kw.get("mic_path"):
            speakers = {"Moi": "", "Autres": ""}
            segments[0]["speaker"] = "Autres"
            segments.append({"id": 2, "start": 2, "end": 3, "speaker": "Moi", "text": f"{Path(kw['mic_path']).stat().st_size} bytes"})
        meta = {
            "job_id": job_id, "source": str(path), "mic_source": str(kw.get("mic_path") or ""), "date": "2026-12-29T10:00:00", "duration_s": 2.0,
            "segments_count": len(segments), "language": "fr", "requested_language": "fr",
            "speakers": speakers, "diarization_enabled": True,
            "warnings": [] if speakers else ["Locuteurs non détectés : essai."],
            "segments": segments,
            "txt_path": paths["txt"], "srt_path": paths["srt"], "json_path": paths["json"],
        }
        Path(paths["json"]).write_text(json.dumps(meta), encoding="utf-8")
        return meta
    return transcribe
