"""Second round: can Whisper itself do better, and say when it is unsure?

whisper_names  the app's engine, given the names of vocabulaire.txt
faster         the same model through faster-whisper, which keeps the chance of each word
faster_names   the same, given the names

Reads the sounds already prepared, and never touches the results of the first round."""
import json

from audio import RESULTS, attempt, terms


def main() -> None:
    import torch
    device = "cuda" if torch.cuda.is_available() else "cpu"
    kind = "float16" if device == "cuda" else "int8"
    names = ", ".join(terms())
    folders = sorted(p for p in RESULTS.iterdir() if (p / "whisper.json").exists())
    language = {f: json.loads((f / "whisper.json").read_text(encoding="utf-8")).get("language") or "fr" for f in folders}
    print(f"   {len(folders)} appels, {len(terms())} noms", flush=True)

    from faster_whisper import WhisperModel
    held = {}

    def faster(folder, hot):
        if "faster" not in held:
            held["faster"] = WhisperModel("large-v3", device=device, compute_type=kind)
        found, _ = held["faster"].transcribe(str(folder / "audio.wav"), language=language[folder], beam_size=5, vad_filter=True,
                                             condition_on_previous_text=False, word_timestamps=True, hotwords=hot or None)
        return {"words": [{"w": w.word.strip(), "s": round(w.start, 2), "e": round(w.end, 2), "p": round(w.probability, 3)}
                          for seg in found for w in seg.words or [] if w.word.strip()]}

    for folder in folders:
        attempt(folder, "faster", lambda: faster(folder, ""), language[folder])
        if names:
            attempt(folder, "faster_names", lambda: faster(folder, names), [language[folder], names])
    held.clear()
    if not names:
        return

    import whisperx

    def app(folder):
        if "app" not in held:
            held["app"] = whisperx.load_model("large-v3", device=device, compute_type=kind, language=None, asr_options={"hotwords": names})
        out = held["app"].transcribe(whisperx.load_audio(str(folder / "audio.wav")), batch_size=16, language=language[folder])
        # Only the words matter here: they are compared by order, not by time.
        return {"words": [{"w": w, "s": None, "e": None, "p": None} for seg in out["segments"] for w in seg["text"].split()]}

    for folder in folders:
        attempt(folder, "whisper_names", lambda: app(folder), [language[folder], names])


if __name__ == "__main__":
    main()
