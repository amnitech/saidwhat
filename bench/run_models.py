"""The candidates: Cohere Transcribe 2, Granite Speech 5 (alone, then with the names), Nemotron voices."""
import gc
import os
import sys

from audio import attempt, calls, quiet_cuts, samples, terms

LANGUAGE = os.environ.get("BENCH_LANGUAGE") or "fr"
COHERE = os.environ.get("COHERE") or "CohereLabs/cohere-transcribe-2.0"
GRANITE = "ibm-granite/granite-speech-5.0-2b"
NEMOTRON = "nvidia/Nemotron-3-Diarization"
NAMES = {"fr": "French", "en": "English", "de": "German", "es": "Spanish", "pt": "Portuguese", "ja": "Japanese"}


def sure_words(tokenizer, tokens: list[int], chances: list[float]) -> list[tuple[str, float]]:
    """The words of a sequence, each with the chance of its weakest piece."""
    special, out, kept, text = set(tokenizer.all_special_ids), [], [], ""
    for token, chance in zip(tokens, chances):
        if token in special:
            continue
        kept.append(token)
        now = tokenizer.decode(kept)
        added, text = now[len(text):], now
        for i, piece in enumerate(added.split(" ")):
            if i > 0 or not out:
                out.append(["", 1.0])
            if piece:
                out[-1][0] += piece
                out[-1][1] = min(out[-1][1], chance)
    return [(w, round(p, 3)) for w, p in out if w.strip()]


def join(sure: list[tuple[str, float]], timed: list[dict], shift: float) -> list[dict]:
    """Give each word its time. One the aligner left out stays, without a time."""
    from difflib import SequenceMatcher
    out = [{"w": w, "s": None, "e": None, "p": p} for w, p in sure]
    blocks = SequenceMatcher(None, [w for w, _ in sure], [c["text"].strip() for c in timed], autojunk=False)
    for m in blocks.get_matching_blocks():
        for i in range(m.size):
            s, e = timed[m.b + i]["timestamp"]
            out[m.a + i].update(s=round(s + shift, 2), e=round(e + shift, 2))
    return out


def cohere(torch, device):
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
    processor = AutoProcessor.from_pretrained(COHERE)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(COHERE, dtype=torch.bfloat16 if device == "cuda" else torch.float32).to(device).eval()
    lang = None if LANGUAGE == "auto" else LANGUAGE

    def work(folder):
        sound, words = samples(folder / "audio.wav"), []
        # Pieces keep memory flat; the model cuts each one again by itself.
        for start, end in quiet_cuts(sound, 120.0):
            x = processor.apply_transcription_request(sound[start:end], language=lang).to(device, dtype=model.dtype)
            with torch.inference_mode():
                out = model.generate(**x, return_alignment_logits=True, output_logits=True)
            texts = processor.decode(out.sequences, skip_special_tokens=True)
            timed = processor.align_word_timestamps(texts, out.alignment_logits, x["attention_mask"],
                                                    language=lang or "fr", audio_chunk_index=x["audio_chunk_index"])
            timed = timed[0] if isinstance(timed, list) else timed
            size, sure = len(out.logits), []
            picked = out.sequences[:, -size:]
            chances = torch.stack([torch.softmax(step.float(), -1).gather(1, picked[:, i:i + 1]).squeeze(1)
                                   for i, step in enumerate(out.logits)], 1).tolist()
            for tokens, row in zip(picked.tolist(), chances):
                sure += sure_words(processor.tokenizer, tokens, row)
            words += join(sure, timed["chunks"], start / 16000)
        return {"words": words, "model": COHERE}
    return work


def granite(torch, device):
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
    processor = AutoProcessor.from_pretrained(GRANITE)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(GRANITE, dtype=torch.bfloat16 if device == "cuda" else torch.float32).to(device).eval()
    tok = processor.tokenizer

    def work(folder, names):
        ask = "transcribe the speech with proper punctuation and capitalization."
        if names:
            ask = "transcribe the speech to text. Keywords: " + ", ".join(names)
        elif LANGUAGE in NAMES:
            ask = (f"The speech is in {NAMES[LANGUAGE]}. Transcribe it exactly; do not translate. "
                   "can you transcribe the speech into a written format?")
        prompt = tok.apply_chat_template([{"role": "user", "content": "<|audio|>" + ask}],
                                         tokenize=False, add_generation_prompt=True)
        sound, words = samples(folder / "audio.wav"), []
        for start, end in quiet_cuts(sound, 40.0):
            piece = torch.from_numpy(sound[start:end].copy()).unsqueeze(0)
            x = processor(prompt, piece, device=device, return_tensors="pt").to(device)
            with torch.inference_mode():
                out = model.generate(**x, max_new_tokens=600, do_sample=False, num_beams=1)
            text = tok.decode(out[0, x["input_ids"].shape[-1]:], skip_special_tokens=True)
            # No time per word here: the piece says roughly where, nothing more.
            words += [{"w": w, "s": None, "e": None, "p": None} for w in text.split()]
        return {"words": words, "model": GRANITE}
    return work


def nemotron(torch, device):
    from transformers import AutoModelForAudioFrameClassification, AutoProcessor
    processor = AutoProcessor.from_pretrained(NEMOTRON)
    model = AutoModelForAudioFrameClassification.from_pretrained(NEMOTRON).to(device).eval()

    def work(folder):
        x = processor(samples(folder / "audio.wav"), sampling_rate=16000).to(device, dtype=model.dtype)
        with torch.inference_mode():
            logits = model(**x).logits
        found = processor.extract_speaker_dict(logits, x["attention_mask"])[0]
        return {"turns": [{"s": round(float(t["Start"]), 2), "e": round(float(t["End"]), 2), "who": str(t["Speaker"])}
                          for t in found]}
    return work


def main() -> None:
    folders, names = calls(), terms()
    if not folders:
        sys.exit(1)
    import torch
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"   {len(names)} noms dans le vocabulaire", flush=True)

    def each(load, runs):
        """Load a model once, only if a call needs it, then give its memory back."""
        held = {}

        def get():
            if "work" not in held:
                held["work"] = load(torch, device)
            return held["work"]
        for folder in folders:
            for name, args, inputs in runs:
                attempt(folder, name, lambda: get()(folder, *args), inputs)
        held.clear()
        gc.collect()
        if device == "cuda":
            torch.cuda.empty_cache()

    only = set((os.environ.get("ONLY") or "cohere granite nemotron").split())
    if "cohere" in only:
        each(cohere, [("cohere", (), LANGUAGE)])
    if "granite" in only:
        runs = [("granite", ([],), LANGUAGE)]
        if names:
            runs.append(("granite_names", (names,), names))
        each(granite, runs)
    if "nemotron" in only:
        each(nemotron, [("voices_nemotron", (), None)])


if __name__ == "__main__":
    main()
