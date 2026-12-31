# Bench: which model hears best?

Runs today's engine and three candidates on your own calls, then asks you to listen only where they disagree, without saying who wrote what.

| | Today | Candidates |
|---|---|---|
| Words | Whisper large-v3 | Cohere Transcribe 2, Granite Speech 5 (alone, then with your names) |
| Voices | pyannote 3.1 | pyannote community-1, Nemotron 3 Diarization |

## Run it

1. Put two or three recordings in `bench/calls/`. Any audio or video file. Ten minutes are taken from the middle of each.
2. Optional: write your names in `bench/calls/vocabulaire.txt`, one per line.
3. pyannote needs the `HF_TOKEN` the app already uses. For community-1, accept its conditions once on [its page](https://huggingface.co/pyannote/speaker-diarization-community-1). Without that, it is marked as failed and the rest goes on.
4. From the root of the repository:

```
docker compose -f bench/compose.yml up --build
```

The first run downloads about 15 GB. When the terminal says `Prêt`, open http://localhost:8502.

Listen, choose, stop and come back when you like. **Copier le bilan** gives numbers only, no word of your calls.

Settings: `MINUTES=5`, `BENCH_LANGUAGE=auto` (or `en`). Running again keeps what is done.

## What it measures, and what it does not

- Thirty disagreements per call are drawn at random: they give the error rates. Up to thirty more hold a name, a number or a negation.
- A mistake that every engine makes is never shown. Real error rates are higher than what the report says.
- `doubt`: whether an engine is unsure of itself where it is wrong. If so, the app can flag words without a second model.
- `memory_gb` leaves out Whisper itself, which does not use PyTorch.
- `cohere_and_whisper`: how often a second listening would be right to object.

Recordings and results stay in `bench/calls` and `bench/results`, which Git and Docker images ignore.

## Second round, without listening again

Gives Whisper the names of `vocabulaire.txt`, tries it through faster-whisper, and measures which signals point at its real mistakes. It uses the answers already given and leaves the first results alone.

```
docker compose -f bench/compose.yml run --rm --build whisper sh -c "python3 run_second.py && python3 second_report.py"
```

New mistakes made elsewhere are not judged, only counted (`places_unlike_whisper`). `names_written` follows the order of the vocabulary.
