<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.svg">
  <img alt="A wolf drawn with a single line that turns into two voices, then into text" src=".github/assets/banner-light.svg">
</picture>

# saidwhat

**Who said what, and what to do about it. Transcribed on your own machine.**

[![MIT](https://img.shields.io/badge/license-MIT-141414)](LICENSE)

Record a call from your browser, or drop in a recording of a meeting or an interview. You get the text with each speaker named, then an analysis you choose: summary, action items, what the customer is really struggling with. In French or English.

![The saidwhat dashboard: the transcript on the left with each speaker named, the analysis on the right](.github/assets/dashboard.png)

<sub>The real interface, showing the fictional interview from <code>fixtures/</code>. The analysis was written by Claude with the <code>user_pain_extraction</code> pattern.</sub>

- **The audio stays with you.** Transcription and speaker detection run on your GPU, with [WhisperX](https://github.com/m-bain/whisperX) and [pyannote](https://huggingface.co/pyannote/speaker-diarization-3.1).
- **You choose where the analysis runs.** On your machine with [Ollama](https://ollama.com), or through [OpenRouter](https://openrouter.ai), in which case the transcript text is sent there.
- **An analysis is a text file.** Write your own in Markdown and drop it in a folder, an idea borrowed from [Fabric](https://github.com/danielmiessler/fabric).
- **It answers with your context.** A profile says who you are and what you are building, and the analysis takes it into account.
- **Everything can be exported**: TXT, SRT subtitles, JSON.

> En français : l'interface est bilingue (bouton FR | EN), et le [document de conception](DESIGN.md) est en français.

> **Being rebuilt.** A correction screen that learns your names and your jargon, and newer speech models are on their way. What is here today works, and is tested.

## Quick start (Docker)

```bash
# 1. One-time: let Docker use the GPU
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker
docker run --rm --gpus all nvidia/cuda:12.6.0-base-ubuntu22.04 nvidia-smi   # sanity check

# 2. Get the code and configure secrets
git clone https://github.com/amnitech/saidwhat.git
cd saidwhat
cp .env.example .env        # then edit .env: HF_TOKEN=..., OPENROUTER_API_KEY=...

# 3. Run
docker compose up --build
```

Open **http://127.0.0.1:8501**. The first transcription downloads about 4 GB of models into the `model-cache` Docker volume, so it is slow once and fast afterwards.

## Record a call

Click **Record a call**, share your **entire screen with its audio**, and talk. saidwhat keeps two tracks: the computer (the others) and your microphone (you), so it knows what you said without guessing. The picture is not recorded.

- Works in **Chrome and Edge on a computer**. Firefox and Safari don't share the computer's sound: use *Microphone only* there.
- **Wear a headset**, or your microphone hears the others too. Repeated passages are removed, and the transcript says so.
- Keep the page open: the recording is sent when you stop. **Tell the participants** they are being recorded.
- Open the app at `http://localhost:8501`: browsers refuse the microphone on a plain `http://` network address.

## How it works

```
upload (.mp3 .m4a .wav .mp4 .mkv …)
   │
   ▼
ffmpeg (video → audio) ─► WhisperX transcribe ─► align ─► pyannote diarize
                                                              │
                         output/jobs/<job_id>/transcript.{txt,srt,json}
                                                              │
   pattern (system.md) + profile (optional) + transcript ─────┘
   │
   ▼
OpenRouter (Claude & others)  or  local Ollama ─► streamed to the UI (SSE)
                                                ─► output/jobs/<job_id>/analyses/*.md
```

## Requirements

- Linux with an **NVIDIA GPU** and a recent driver (8 GB+ of VRAM recommended for `large-v3`; smaller models work with less, set in `config.yaml`).
- **Docker** Engine 20.10+ with the Compose v2 plugin and the **NVIDIA Container Toolkit**, or Python 3.10+ and `ffmpeg` to run without Docker.
- A **Hugging Face token** for speaker diarization. Accept the model terms first:
  [speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1) and
  [segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0). Without it, transcription still works but speakers aren't detected.
- For AI analysis: an **[OpenRouter](https://openrouter.ai/keys) API key** and/or a local **[Ollama](https://ollama.com)** (see [Analysis providers](#analysis-providers)).

## Run without Docker

```bash
./setup.sh                  # creates venv/, installs requirements, creates .env
source venv/bin/activate
python -m uvicorn app.main:app --host 127.0.0.1 --port 8501
```

## Analysis providers

Each pattern declares its provider in `patterns/<name>/pattern.yaml`:

| Pattern | Default provider | What it does |
|---|---|---|
| `summarize_meeting` | Ollama (`magistral`) | Structured summary: key points, decisions, next steps |
| `extract_tasks` | Ollama (`magistral`) | Action items, decisions, deadlines |
| `clean_transcript` | Ollama (`magistral`) | Remove hesitations and repetitions, keep meaning |
| `strategic_reframe` | OpenRouter | Re-read the conversation through your profile's vision |
| `competitive_teardown` | OpenRouter | Strengths, weaknesses and positioning vs. a competitor |
| `user_pain_extraction` | OpenRouter | Real user pains vs. stated wishes |

- If OpenRouter fails, OpenRouter patterns fall back to Ollama.
- **Ollama patterns have no fallback.** If you don't run Ollama, set `provider: openrouter` (or `auto`, which uses `ai.default_provider` from `config.yaml`) in those three `pattern.yaml` files.
- **Ollama options:**
  - *On the host*: works out of the box without Docker (`http://localhost:11434`). From Docker, the container reaches the host at `http://host.docker.internal:11434`; on Linux, Ollama must listen beyond 127.0.0.1 (e.g. `OLLAMA_HOST=0.0.0.0`, firewall it).
  - *Bundled container*: set `OLLAMA_URL=http://ollama:11434` in `.env`, then
    `docker compose --profile ollama up --build` and `docker compose exec ollama ollama pull magistral`.

## Configuration

| Where | What |
|---|---|
| `.env` | `HF_TOKEN`, `OPENROUTER_API_KEY`, optional `OLLAMA_URL` (overrides `ai.ollama.url`) |
| `config.yaml` → `whisper` | model, device, compute type, **default transcription language** (`fr` / `en` / `auto`), diarization |
| `config.yaml` → `ai` | default provider, OpenRouter model, Ollama URL and model |
| `config.yaml` → `patterns`, `profiles` | default pattern and profile |

## Writing your own patterns and profiles

**Pattern**: create `patterns/<name>/` with
- `system.md`: the system prompt. The transcript is appended to the user message.
- `pattern.yaml`: `name`, `description`, `provider` (`openrouter` / `ollama` / `auto`), `model`, `requires_profile`, …

Copy an existing pattern as a starting point.

**Profile**: use **New profile** in the UI, or copy `profiles/TEMPLATE.yaml.example`. `profiles/exemple-fondateur.yaml` is a fictional worked example. Sample transcripts to try patterns on are in `fixtures/`.

## Command-line transcription

```bash
python transcribe.py                       # transcribe everything in input/audio and input/video
python transcribe.py recording.mp3 --language en --diarize
python transcribe.py --help                # model, device, compute type, diarization options…
```

## HTTP API

The dashboard is a thin client over a small FastAPI API (interactive docs at `/docs`):

| Method & path | Purpose |
|---|---|
| `POST /api/upload?language=fr\|en\|auto&diarize=true&min_speakers=&max_speakers=` | Upload a file (multipart `file`, plus an optional `mic` track, max 2 GB) and start transcription |
| `GET /api/jobs`, `GET /api/jobs/{id}`, `DELETE /api/jobs/{id}` | List, inspect, delete jobs (`?delete_files=true&delete_audio=true` also erases the transcript, the analyses and the imported audio) |
| `GET /api/jobs/{id}/stream` | Server-sent events: status, progress, analysis chunks |
| `PATCH /api/jobs/{id}/speakers` | Rename speakers (`{"SPEAKER_00": "Alice"}`) |
| `POST /api/jobs/{id}/analyze` | Run a pattern (`pattern`, `profile`, optional `angle_override`) |
| `GET /api/jobs/{id}/download/{txt\|srt\|json}` | Download the transcript |
| `GET /api/jobs/{id}/analyses`, `GET`/`DELETE /api/jobs/{id}/analyses/{analysis_id}` | Analysis history |
| `GET /api/patterns`, `GET /api/profiles`, `POST /api/profiles`, `GET /api/config`, `GET /api/providers` | Metadata, and whether each analysis provider can answer |

## Security

saidwhat has **no authentication**. Docker Compose publishes it on `127.0.0.1` only. Don't expose it on a network without putting an authenticating reverse proxy in front: anyone who can reach it can upload files and spend your OpenRouter credit.

It only answers to `localhost` and `127.0.0.1`, and refuses requests coming from other websites open in your browser. Behind a proxy or on another host name, list the names it should accept: `SAIDWHAT_HOSTS=transcripts.example.lan`. The proxy must forward `Host` and `X-Forwarded-Proto`.

Profiles you create stay on your machine: git and the Docker image ignore them.

## Development

```bash
pip install -r requirements.txt -r requirements-dev.txt
playwright install chromium
python -m pytest -q
```

The tests don't need a GPU or the Whisper models. Transcription is faked where needed. `tests/browser` drives the real interface in Chromium.

```
app/            FastAPI backend (main.py), transcriber, analyzer, provider runners, static UI
patterns/       analysis patterns (system.md + pattern.yaml)
profiles/       user profiles (YAML)
fixtures/       fictional sample transcripts (FR / EN)
tests/          pytest suite
transcribe.py   standalone CLI
DESIGN.md       design document (French)
```

## Status and known limitations

- The Docker setup has been validated against the Compose spec but not yet smoke-tested end-to-end on a fresh GPU host. Please open an issue if `docker compose up` doesn't work for you.
- Transcription languages are limited to French and English (plus auto-detect) in the UI, although Whisper supports many more.
- Server error messages and some log/progress text are still in French.

## License

[MIT](LICENSE). Built by [Pierre Lanoy](https://amnitech.xyz). The models have their own terms: accept those of pyannote on Hugging Face before use.
