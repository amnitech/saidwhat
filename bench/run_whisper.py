"""Today's engine, with the settings of the app, and the two pyannote versions."""
import os
import sys

from audio import attempt, calls

LANGUAGE = os.environ.get("BENCH_LANGUAGE") or "fr"
VOICES = {"pyannote31": "pyannote/speaker-diarization-3.1", "community1": "pyannote/speaker-diarization-community-1"}


def main() -> None:
    folders = calls()
    if not folders:
        sys.exit(1)
    import torch
    import whisperx
    device = "cuda" if torch.cuda.is_available() else "cpu"
    loaded = {}

    def speech(folder):
        if "asr" not in loaded:
            loaded["asr"] = whisperx.load_model("large-v3", device=device, language=None,
                                                compute_type="float16" if device == "cuda" else "int8")
        sound = whisperx.load_audio(str(folder / "audio.wav"))
        lang = loaded["asr"].detect_language(sound) if LANGUAGE == "auto" else LANGUAGE
        out = loaded["asr"].transcribe(sound, batch_size=16, language=lang)
        if lang not in loaded:
            loaded[lang] = whisperx.load_align_model(language_code=lang, device=device)
        out = whisperx.align(out["segments"], *loaded[lang], sound, device, return_char_alignments=False)
        words = []
        for seg in out["segments"]:
            for w in seg.get("words", []):
                words.append({"w": w["word"].strip(), "s": w.get("start"), "e": w.get("end"), "p": w.get("score")})
        return {"language": lang, "words": [w for w in words if w["w"]]}

    for folder in folders:
        attempt(folder, "whisper", lambda: speech(folder), LANGUAGE)
    loaded.clear()
    if device == "cuda":
        torch.cuda.empty_cache()

    token = os.environ.get("HF_TOKEN")
    from whisperx.diarize import DiarizationPipeline

    def voices(folder, model):
        if not token:
            raise RuntimeError("HF_TOKEN absent des réglages de saidwhat")
        if model not in loaded:
            loaded[model] = DiarizationPipeline(model_name=model, token=token, device=device)
        table = loaded[model](whisperx.load_audio(str(folder / "audio.wav")))
        return {"turns": [{"s": round(float(r.start), 2), "e": round(float(r.end), 2), "who": str(r.speaker)}
                          for r in table.itertuples()]}

    for name, model in VOICES.items():
        for folder in folders:
            attempt(folder, f"voices_{name}", lambda: voices(folder, model))
        loaded.clear()


if __name__ == "__main__":
    main()
