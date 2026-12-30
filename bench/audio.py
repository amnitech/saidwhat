"""Prepare the calls: 16 kHz mono, and at most MINUTES of each."""
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

HERE = Path(__file__).parent
CALLS, RESULTS = HERE / "calls", HERE / "results"
SOUNDS = {".wav", ".mp3", ".m4a", ".mp4", ".webm", ".ogg", ".opus", ".flac", ".mkv", ".mov", ".aac"}
MINUTES = float(os.environ.get("MINUTES") or 10)


def _length(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0  # browser recordings carry no duration


def calls() -> list[Path]:
    """The folder of results of each call, its sound ready in audio.wav."""
    ready = []
    for path in sorted(CALLS.iterdir()):
        if path.suffix.lower() not in SOUNDS:
            continue
        folder = RESULTS / path.name
        wav, note = folder / "audio.wav", folder / "source.json"
        want = {"minutes": MINUTES, "size": path.stat().st_size, "changed": int(path.stat().st_mtime)}
        if not wav.exists() or not note.exists() or json.loads(note.read_text()) != want:
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.iterdir():
                old.unlink()  # results of another version of this sound
            length, keep = _length(path), MINUTES * 60
            start = (length - keep) / 2 if length > keep else 0
            done = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(start), "-i", str(path), "-t", str(keep),
                                   "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
                                  capture_output=True, text=True)
            if done.returncode or not wav.exists():
                print(f"!! {path.name} : illisible. {done.stderr.strip()[-200:]}", flush=True)
                continue
            note.write_text(json.dumps(want))
        ready.append(folder)
    if not ready:
        print("!! Aucun enregistrement dans bench/calls.", flush=True)
    return ready


def terms() -> list[str]:
    """The names to listen for, one per line. "heard = right" keeps the right side."""
    path = CALLS / "vocabulaire.txt"
    if not path.exists():
        return []
    lines = (line.split("=")[-1].strip() for line in path.read_text(encoding="utf-8-sig").splitlines())
    return list(dict.fromkeys(line for line in lines if line and not line.startswith("#")))


def samples(path: Path):
    import numpy as np
    with wave.open(str(path)) as f:
        return np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768


def quiet_cuts(sound, longest: float = 60.0, rate: int = 16000) -> list[tuple[int, int]]:
    """Pieces of at most `longest` seconds, each cut at the quietest moment of its last third."""
    import numpy as np
    cuts, at, most, step = [], 0, int(longest * rate), rate // 10
    while len(sound) - at > most:
        low = at + most * 2 // 3
        window = np.abs(sound[low:at + most])
        level = window[:len(window) // step * step].reshape(-1, step).mean(axis=1)
        cut = low + int(level.argmin()) * step + step // 2
        cuts.append((at, cut))
        at = cut
    return cuts + [(at, len(sound))]


def write(folder: Path, name: str, data: dict) -> None:
    draft = folder / f"{name}.tmp"
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    draft.replace(folder / f"{name}.json")


def attempt(folder: Path, name: str, work, inputs=None) -> None:
    """Run one model on one call. A failure is written down, and stops nothing."""
    import time
    import traceback
    path = folder / f"{name}.json"
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        if "error" not in old and old.get("inputs") == inputs:
            print(f"   {folder.name} · {name} : déjà fait", flush=True)
            return
    try:
        torch = sys.modules.get("torch")
        cuda = bool(torch and torch.cuda.is_available())
        if cuda:
            torch.cuda.reset_peak_memory_stats()
        start = time.time()
        data = work()
        data["seconds"] = round(time.time() - start, 1)
        if cuda:
            data["memory_gb"] = round(torch.cuda.max_memory_allocated() / 1e9, 1)
        print(f"   {folder.name} · {name} : {data['seconds']} s", flush=True)
    except Exception as exc:
        traceback.print_exc()
        data = {"error": f"{type(exc).__name__}: {exc}"[:400]}
        print(f"!! {folder.name} · {name} : {data['error']}", flush=True)
    write(folder, name, {**data, "inputs": inputs})
