"""A call on loudspeakers: only the computer leaves the microphone."""
import shutil
import subprocess
import wave

import numpy as np
import pytest

from app import echo, sound, transcriber
from app.echo import RATE


def voice(seed, seconds=24):
    """Not speech, but shaped like it: bursts of coloured noise, with silences."""
    rng = np.random.default_rng(seed)
    n = seconds * RATE
    x = np.convolve(rng.standard_normal(n), np.exp(-np.arange(40) / 8), "same")
    talk = np.repeat(rng.random(seconds * 4) > .45, RATE // 4)
    soft = np.convolve(talk.astype(float), np.hanning(800) / np.hanning(800).sum(), "same")
    return x * soft * .08 / x.std()


def heard(x, delay=.09, level=.7, seed=9):
    """The same sound in a room, through loudspeakers."""
    rng, size = np.random.default_rng(seed), 3200
    room = rng.standard_normal(size) * 10 ** (-3 * np.arange(size) / size) * .06
    room[0] = 1
    late = np.concatenate([np.zeros(int(delay * RATE)), x])[:len(x)]
    n = 2 * len(x)
    return np.fft.irfft(np.fft.rfft(late, n) * np.fft.rfft(room, n))[:len(x)] * level


def pcm(x):
    return (np.clip(x, -1, 1) * 32767).astype(np.int16)


def db(x):
    return 10 * np.log10((x ** 2).mean() + 1e-12)


@pytest.fixture(scope="module")
def me():
    return voice(1)


@pytest.fixture(scope="module")
def them():
    return voice(2)


def test_the_computer_leaves_and_the_voice_stays(me, them):
    played = heard(them)
    clean = echo.remove(pcm(me + played), pcm(them)) / 32768
    rest = clean - me
    # Everywhere, also while both are talking.
    both = (np.abs(me) > .02) & (np.abs(played) > .02)
    assert both.sum() > RATE
    assert db(rest) < db(played) - 15
    assert db(rest[both]) < db(played[both]) - 12


def test_two_clocks_that_drift(me, them):
    played = heard(them)
    n = np.arange(len(played))
    late = np.interp(n * (1 + 80e-6), n, played)
    rest = echo.remove(pcm(me + late), pcm(them)) / 32768 - me
    assert db(rest) < db(late) - 12


def test_a_delay_that_jumps_when_the_sound_is_shared_again():
    me, them = voice(3, 40), voice(4, 40)
    half = 20 * RATE
    played = np.concatenate([heard(them)[:half], heard(them, delay=.3)[half:]])
    rest = echo.remove(pcm(me + played), pcm(them)) / 32768 - me
    settled = np.r_[0:half - 10 * RATE, half + 10 * RATE:len(me)]
    assert db(rest[settled]) < db(played[settled]) - 12


def test_a_low_voice_that_never_stops_is_kept(them):
    rng = np.random.default_rng(5)
    low = np.convolve(rng.standard_normal(len(them)), np.exp(-np.arange(40) / 8), "same")
    low *= .008 / low.std()
    clean = echo.remove(pcm(low + heard(them)), pcm(them)) / 32768
    kept = (clean @ low) / (low @ low)
    assert 20 * np.log10(kept) > -4


def test_an_old_delay_that_comes_back():
    me, them, third = voice(6, 60), voice(7, 60), 20 * RATE
    a, b = heard(them), heard(them, delay=.3)
    played = np.concatenate([a[:third], b[third:2 * third], a[2 * third:]])
    assert [round(base / RATE, 2) for _, _, base in echo._align(pcm(me + played), pcm(them))] == [.09, .3, .09]


def test_a_headset_changes_nothing(me, them):
    assert echo.remove(pcm(me), pcm(them)) is None
    assert echo.remove(pcm(me), pcm(them * 0)) is None
    assert echo.remove(pcm(me[:100]), pcm(them[:100])) is None


@pytest.mark.parametrize("delay", [.01, .03, .05, .33])
def test_my_own_voice_sent_back_does_not_erase_me(me, delay):
    back = np.concatenate([np.zeros(int(RATE * delay)), me])[:len(me)] * .5
    assert echo.remove(pcm(me), pcm(back)) is None


def test_a_track_longer_than_the_other_keeps_its_end(me, them):
    clean = echo.remove(pcm(me + heard(them)), pcm(them[:-RATE]))
    assert len(clean) == len(me)


def write(path, x):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(RATE)
        f.writeframes(pcm(x).tobytes())


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_the_copy_is_cleaned_and_the_recording_kept(tmp_path, me, them):
    call, mic, job = tmp_path / "call.wav", tmp_path / "_micro.wav", tmp_path / "job"
    write(call, them), write(mic, heard(them))
    before = mic.read_bytes()
    clean = transcriber._without_echo(mic, call, job)
    assert clean == job / "micro.flac" and mic.read_bytes() == before
    assert sorted(p.name for p in job.iterdir()) == ["micro.flac"]
    assert db(echo._read_track(clean) / 32768) < db(heard(them)) - 15
    # The others are heard once: what is played back is the call alone.
    sound.prepare(job, call, mic)
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(job / "listen.mp3"), "-ar", str(RATE), "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    assert abs(db(np.frombuffer(raw, np.int16) / 32768) - db(them)) < .5


def test_a_failure_leaves_the_recording(tmp_path):
    mic = tmp_path / "_micro.webm"
    mic.write_bytes(b"not a sound")
    assert transcriber._without_echo(mic, mic, tmp_path / "job") == mic
