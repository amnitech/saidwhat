"""The recording as the screen needs it: one small file any browser can seek in,
and the shape of the sound."""
from __future__ import annotations

import json
import subprocess
import threading
from array import array
from pathlib import Path

from app.vocabulary import write_json

_lock = threading.Lock()
RATE = 4000
CLEAN_MIC = "micro.flac"  # the microphone without the loudspeakers, see echo.py


def prepare(folder: Path, source: Path, mic: Path | None) -> dict:
    """Make listen.mp3 and sound.json if missing. A call has two tracks: they are
    mixed for listening only."""
    out, shape = folder / "listen.mp3", folder / "sound.json"
    with _lock:
        if out.is_file() and shape.is_file():
            return json.loads(shape.read_text(encoding="utf-8"))
        if not source.is_file():
            raise FileNotFoundError(source)
        folder.mkdir(parents=True, exist_ok=True)
        draft = folder / "listen.tmp.mp3"
        if (folder / CLEAN_MIC).is_file():
            mic = folder / CLEAN_MIC  # otherwise the others would be heard twice
        inputs = ["-i", str(source)]
        mix = ["-map", "0:a:0"]
        if mic and mic.is_file():
            inputs += ["-i", str(mic)]
            mix = ["-filter_complex", "[0:a:0][1:a:0]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95[a]",
                   "-map", "[a]"]
        try:
            _run(["ffmpeg", "-y", "-loglevel", "error", *inputs, *mix, "-ac", "1", "-ar", "24000",
                  "-c:a", "libmp3lame", "-b:a", "48k", str(draft)])
            raw = _run(["ffmpeg", "-loglevel", "error", "-i", str(draft), "-ac", "1", "-ar", str(RATE),
                        "-f", "s16le", "-"])
            data = _shape(raw)
            draft.replace(out)
        finally:
            draft.unlink(missing_ok=True)
        write_json(shape, data)
        return data


def _run(cmd: list[str]) -> bytes:
    try:
        done = subprocess.run(cmd, capture_output=True)
    except FileNotFoundError as exc:
        raise RuntimeError("ffmpeg est introuvable") from exc
    if done.returncode:
        raise RuntimeError(done.stderr.decode("utf-8", "replace").strip()[-300:] or "ffmpeg a échoué")
    return done.stdout


def _shape(raw: bytes, count: int = 1800) -> dict:
    samples = array("h", raw[:len(raw) // 2 * 2])
    if not samples:
        raise RuntimeError("Aucun son dans ce fichier")
    step = max(1, len(samples) // count)
    peaks = [max(max(part), -min(part)) for part in (samples[i:i + step] for i in range(0, len(samples), step))]
    top = max(peaks) or 1
    return {"duration": round(len(samples) / RATE, 3), "peaks": [round(p / top, 3) for p in peaks]}
