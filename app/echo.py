"""A call on loudspeakers: take out of the microphone what the computer was playing.

The computer has its own track, so what came out of the loudspeakers is known.
For each stretch of the recording, find how the room turned that sound into what
the microphone heard, and subtract it. The voice at the microphone is not
filtered by this first step, even when both people talk at once. A second, gentle
step lowers what the loudspeakers distorted, which no subtraction can reach.
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

RATE = 16000
SIZE, HOP = 1024, 256
TAPS, EARLY = 20, 1           # 320 ms of room, and 16 ms of error on the delay
CHUNK = 10 * RATE // HOP      # the room is learned again every ten seconds
# The room answers after the computer has played, never before. A voice heard first at
# the microphone is the person's own, sent back by a call or by the computer itself.
EARLIEST, LATEST = -int(.005 * RATE), RATE
_WIN = np.sqrt(np.hanning(SIZE + 1)[:-1]).astype(np.float32)


def _frames(x: np.ndarray, first: int, count: int) -> np.ndarray:
    """Spectrum of `count` frames, silence outside the recording."""
    start, stop = first * HOP - SIZE // 2, (first + count - 1) * HOP + SIZE // 2
    part = x[max(0, start):max(0, stop)]
    return _spectra(np.pad(part, (max(0, -start), max(0, stop - start - max(0, -start) - len(part)))))


def _spectra(part: np.ndarray) -> np.ndarray:
    view = np.lib.stride_tricks.sliding_window_view(part.astype(np.float32) / 32768, SIZE)[::HOP]
    return np.fft.rfft(view * _WIN, axis=1).astype(np.complex64)


def _delay(mic: np.ndarray, far: np.ndarray) -> tuple[int, float]:
    """How late the microphone hears the computer, in samples, and how sure that is."""
    n = 2 * len(mic)
    cross = np.fft.rfft(mic, n) * np.conj(np.fft.rfft(far, n))
    peak = np.abs(np.fft.irfft(cross / (np.abs(cross) + 1e-9 * np.abs(cross).max() + 1e-20)))
    reach = np.concatenate([peak[EARLIEST:], peak[:LATEST]])
    best = int(reach.argmax())
    # Their own voice coming back is the stronger of the two: no echo to remove here.
    if peak[n - LATEST:n + EARLIEST].max() > reach[best]:
        return 0, 0.0
    return best + EARLIEST, float(reach[best] / (np.median(reach) + 1e-12))


def _align(mic: np.ndarray, far: np.ndarray) -> list[tuple[int, float, float]]:
    """When the microphone heard the computer: (from this sample, slope, delay). Two
    devices never run at the same speed, and the delay jumps when the sound is shared
    again. Empty: no echo anywhere."""
    span, found = 5 * RATE, []
    for at in range(0, len(mic) - span // 2, span):
        m, f = (x[at:at + span].astype(np.float32) / 32768 for x in (mic, far))
        if np.abs(f).max(initial=0) > .003 and np.abs(m).max(initial=0) > .001:
            lag, trust = _delay(m, f)
            if trust > SURE:
                found.append((at + span // 2, lag))
    # One odd measure between two that agree is a mistake, not a new delay.
    odd = {i for i in range(1, len(found) - 1) if abs(found[i - 1][1] - found[i + 1][1]) < 80
           and abs(found[i][1] - found[i - 1][1]) >= 80}
    runs: list[list] = []   # stretches where the delay only creeps, in order
    for point in (p for i, p in enumerate(found) if i not in odd):
        if runs and abs(runs[-1][-1][1] - point[1]) < 80:
            runs[-1].append(point)
        else:
            runs.append([point])
    runs = [r for r in runs if len(r) > 1]
    starts = [0, *(max(0, r[0][0] - span // 2) for r in runs[1:])]
    return [(start, *_creep(*np.array(run, float).T)) for start, run in zip(starts, runs)]


def _creep(at: np.ndarray, lag: np.ndarray) -> tuple[float, float]:
    """The delay as a line. A slope is only believed when it explains the measures better."""
    level = float(np.median(lag))
    gaps = at[None] - at[:, None]
    apart = gaps >= 10 * RATE
    if apart.sum() < 3:
        return 0.0, level
    slope = float(np.median((lag[None] - lag[:, None])[apart] / gaps[apart]))
    base = float(np.median(lag - slope * at))
    off = lambda a, b: np.abs(lag - a * at - b).mean()  # noqa: E731
    return (slope, base) if abs(slope) < 1e-3 and off(slope, base) < .5 * off(0, level) else (0.0, level)


def _moved(far: np.ndarray, lines: list, start: int, stop: int) -> np.ndarray:
    """The computer track between two moments of the microphone."""
    t, out = np.arange(start, stop), np.zeros(stop - start, np.int16)
    for k, (first, slope, base) in enumerate(lines):
        last = lines[k + 1][0] if k + 1 < len(lines) else stop
        here = (t >= (first if k else start)) & (t < last)
        if here.any():
            out[here] = _read(far, t[here] - (slope * t[here] + base))
    return out


def _read(x: np.ndarray, at: np.ndarray) -> np.ndarray:
    """The samples of x at fractional places, silence outside."""
    whole = np.floor(at).astype(np.int64)
    d = (at - whole).astype(np.float32)
    get = lambda i: np.where((i >= 0) & (i < len(x)), x[np.clip(i, 0, len(x) - 1)], 0).astype(np.float32)  # noqa: E731
    if not d.any():
        return get(whole).astype(np.int16)
    a, b, c, e = (get(whole + k) for k in (-1, 0, 1, 2))
    y = b + .5 * d * (c - a + d * (2 * a - 5 * b + 4 * c - e + d * (3 * (b - c) + e - a)))
    return np.clip(y, -32768, 32767).astype(np.int16)


SURE = 12.0  # an echo stands out of the noise of the correlation by far more


def _taps(spec: np.ndarray) -> np.ndarray:
    """(bins, frames, taps): each frame with the ones before it."""
    view = np.lib.stride_tricks.sliding_window_view(spec, TAPS, axis=0)[..., ::-1]
    return np.ascontiguousarray(view.transpose(1, 0, 2))


def _learn(y, x, w):
    r = np.sqrt(w)
    xw = x * r[..., None]
    turned = np.ascontiguousarray(np.conj(xw).transpose(0, 2, 1))
    return turned @ xw, (turned @ (y * r)[..., None])[..., 0]


def _echo(x, parts):
    """What the microphone heard of the computer, by the best fit over `parts`."""
    cov, vec = sum(p[0] for p in parts), sum(p[1] for p in parts)
    size = np.einsum("bii->b", cov).real / TAPS
    cov = cov + (1e-3 * size + 1e-6)[:, None, None] * np.eye(TAPS, dtype=np.float32)
    room = np.linalg.solve(cov, vec[..., None]).astype(np.complex64)
    return (x @ room)[..., 0]


def _weights(near):
    """A moment when somebody speaks at the microphone says little about the room."""
    power = np.abs(near) ** 2
    power = (power + np.roll(power, 1, 1) + np.roll(power, -1, 1)) / 3
    return 1 / (power + 1e-3 * power.mean(1, keepdims=True) + 1e-7)


def remove(mic: np.ndarray, far: np.ndarray) -> np.ndarray | None:
    """Both tracks as 16-bit samples at 16 kHz. None when the microphone does not
    hear the computer: a headset, or nobody else talking."""
    n = min(len(mic), len(far))
    if n < 2 * RATE:
        return None
    lines = _align(mic[:n], far[:n])
    if not lines:
        return None
    total = n // HOP + 2
    clean = np.zeros(len(mic), np.int16)
    clean[n:] = mic[n:]
    tail = np.zeros(SIZE - HOP, np.float32)
    # A short end is learned with the stretch before it.
    starts = [*range(0, max(1, total - CHUNK // 2), CHUNK), total]

    def study(first, stop):
        y = _frames(mic[:n], first, stop - first).T
        before, count = first - TAPS + 1 + EARLY, stop - first + TAPS - 1
        base = before * HOP - SIZE // 2
        x = _taps(_spectra(_moved(far[:n], lines, base, base + (count - 1) * HOP + SIZE)))
        # What the subtraction leaves is the voice: it must not teach.
        guess = y - _echo(x, [_learn(y, x, _weights(y))])
        return first, y, x, _learn(y, x, _weights(guess))

    def finish(stretch, parts):
        first, y, x, _ = stretch
        echo = _echo(x, parts)
        near = y - echo
        return first, np.fft.irfft((near * _gain(near, echo)).T, SIZE, axis=1).astype(np.float32) * _WIN

    def write(first, block):
        nonlocal tail
        sound = np.zeros(len(block) * HOP + SIZE - HOP, np.float32)
        sound[:len(tail)] = tail
        for i, frame in enumerate(block):
            sound[i * HOP:i * HOP + SIZE] += frame
        sound, tail = sound[:len(block) * HOP], sound[len(block) * HOP:]
        at = first * HOP - SIZE // 2
        a, b = max(0, at), min(n, at + len(sound))
        clean[a:b] = np.clip(sound[a - at:b - at] / (SIZE / HOP / 2), -1, 1) * 32767

    # Each stretch learns the room with the one before it and the one after it.
    # Only a few are held at a time: a long call must fit in memory.
    workers = min(6, os.cpu_count() or 1)
    with ThreadPoolExecutor(workers) as pool:
        ahead, last = deque(), None
        todo = iter(zip(starts, starts[1:]))
        window: list = []
        done: deque = deque()
        while True:
            while len(ahead) < workers and (span := next(todo, None)):
                ahead.append(pool.submit(study, *span))
            if not ahead:
                break
            window.append(ahead.popleft().result())
            if len(window) > 1:
                parts = [last, window[0][3], window[1][3]] if last else [window[0][3], window[1][3]]
                done.append(pool.submit(finish, window[0], parts))
                last = window.pop(0)[3]
            while len(done) > workers:
                write(*done.popleft().result())
        done.append(pool.submit(finish, window[0], [last, window[0][3]] if last else [window[0][3]]))
        for result in done:
            write(*result.result())
    return clean


def _read_track(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE),
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw[:len(raw) // 2 * 2], np.int16)


def clean_track(mic: Path, call: Path, target: Path) -> bool:
    """Write `target`, the microphone without the computer. False: nothing to remove.
    In a process of its own: it gives its memory back, and the matrix library, which
    would start as many threads as there are cores in each of ours, is kept to one."""
    target.unlink(missing_ok=True)
    one = {f"{name}_NUM_THREADS": "1" for name in ("OPENBLAS", "MKL", "OMP")}
    done = subprocess.run([sys.executable, "-m", "app.echo", *(str(p.resolve()) for p in (mic, call, target))],
                          cwd=Path(__file__).resolve().parent.parent, env={**os.environ, **one}, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(done.stderr.strip()[-500:] or "echo removal stopped")
    return target.is_file()


def _clean(mic: Path, call: Path, target: Path) -> None:
    clean = remove(_read_track(mic), _read_track(call))
    if clean is None:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_name(f"draft.{target.name}")
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-",
                        str(draft)], input=clean.data, capture_output=True, check=True)
        draft.replace(target)
    finally:
        draft.unlink(missing_ok=True)


def _gain(near: np.ndarray, echo: np.ndarray) -> np.ndarray:
    """Lower what still follows the loudspeakers once the echo is subtracted."""
    left, played = _spread(np.abs(near) ** 2), _spread(np.abs(echo) ** 2)
    loud = played > .1 * played.mean(1, keepdims=True) + 1e-7
    # What is left of them rises and falls with them; a voice at the microphone does
    # not. The smaller of two measures: this link, and the quietest third of the rest.
    held = np.where(loud, played, 0)
    share = loud.sum(1, keepdims=True) + 1e-9
    swing = np.where(loud, played - held.sum(1, keepdims=True) / share, 0)
    link = np.maximum((swing * left).sum(1) / ((swing * played).sum(1) + 1e-12), 0)
    ratio = np.sort(np.where(loud, left / (played + 1e-12), np.inf), axis=1)
    count = loud.sum(1)
    leak = np.where(count > 8, ratio[np.arange(len(ratio)), count // 3], 0.0)
    rest = np.minimum(np.minimum(leak, 1.5 * link), 1.0)[:, None] * played
    each = np.maximum(1 - 2 * rest / (left + 1e-12), .05) ** .5
    # The whole moment holds no more than such a rest: the microphone was silent.
    speech = slice(8, 220)   # 125 Hz to 3.4 kHz
    row = np.ones(9) / 9
    have, expect = (np.convolve(p[speech].sum(0), row, "same") for p in (left, rest))
    alone = np.clip((have / (expect + 1e-9) - 2) / 3, .1, 1)
    return each * alone


def _spread(p: np.ndarray) -> np.ndarray:
    p = np.pad(p, ((0, 0), (1, 1)), "edge")
    return (p[:, :-2] + 2 * p[:, 1:-1] + p[:, 2:]) / 4


if __name__ == "__main__":
    _clean(*map(Path, sys.argv[1:4]))
