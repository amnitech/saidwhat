<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.svg">
  <img alt="A wolf drawn with a single line that turns into two voices, then into text" src=".github/assets/banner-light.svg">
</picture>

# saidwhat

**Who said what, and what to do about it. Transcribed on your own machine.**

[![MIT](https://img.shields.io/badge/license-MIT-141414)](LICENSE)

Record a call from your browser, or drop in a recording. saidwhat writes the text with each speaker named, points at the names it probably misheard, and turns the conversation into a report where **every line plays the sentence it comes from**. In French or English.

![The review screen: the text with each voice, three doubtful names in orange, and the sound of the whole conversation underneath](.github/assets/review.png)

<sub>The real interface, on the fictional example it ships with: click <b>Open the fictional example</b>, no GPU and no key needed.</sub>

- **It knows the names it gets wrong.** Speech models write "le vélo" for the company Levéo, every time. Teach a name once: saidwhat finds the other places by spelling and by sound, you listen, and accept them one by one or all together.
- **It asks about the words it does not know.** At the first opening, names and words no dictionary holds are listed once each: listen, confirm or correct, and the answer applies to the whole recording. No second model involved.
- **Nothing changes behind your back.** What the machine heard is kept as is. Your corrections are a separate list, visible in the text, and all of them can be undone.
- **The report has evidence.** Summary, decisions, actions, open questions: each line cites its sentences, a second pass checks them, and what does not hold is set apart. Ask your own questions the same way.
- **The sound stays with you**, and so does the text unless you say otherwise. Transcription runs on your GPU with [WhisperX](https://github.com/m-bain/whisperX) and [pyannote](https://huggingface.co/pyannote/speaker-diarization-community-1). See [100 % local](#100--local).
- **You can take everything out**: Markdown, TXT, SRT subtitles, JSON, MP3.

![The report: each decision and action with the moment it was said](.github/assets/report.png)

> En français : l'interface est bilingue (bouton FR / EN en haut à droite) et les messages aussi.

## Quick start (Docker)

```bash
# 1. One-time: let Docker use the GPU
sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker
docker run --rm --gpus all nvidia/cuda:12.6.0-base-ubuntu22.04 nvidia-smi   # sanity check

# 2. Get the code and configure secrets
git clone https://github.com/amnitech/saidwhat.git
cd saidwhat
cp .env.example .env        # then edit .env: HF_TOKEN=... (the OpenRouter key is optional)

# 3. Run
docker compose up --build
```

Open **http://127.0.0.1:8501**. The first transcription downloads about 4 GB of models into the `model-cache` Docker volume, so it is slow once and fast afterwards.

## Record a call

Click **Record a call**, share your **entire screen with its audio**, and talk. saidwhat keeps two tracks: the computer (the others) and your microphone (you), so it knows what you said without guessing. The picture is not recorded.

- Works in **Chrome and Edge on a computer**. Firefox and Safari don't share the computer's sound: use *Microphone only* there.
- **Headset or loudspeakers.** On loudspeakers your microphone hears the others too: after the call, saidwhat subtracts the computer track from it (`app/echo.py`). Your original recording is kept. Loud, distorting loudspeakers or an echoing room leave a little of it: a headset remains the safest.
- **Share the entire screen, not a tab**: a tab only gives its own sound.
- If the tab closes or the browser crashes, the home page offers the recording again: a copy is kept in the browser every second until the server has it.
- **Tell the participants** they are being recorded.
- Open the app at `http://localhost:8501`: browsers refuse the microphone on a plain `http://` network address.

## 100 % local

Three programs do the work, and all three can run on your machine:

| Step | What runs | Where |
|---|---|---|
| Speech to text | Whisper `large-v3`, through WhisperX | Always on your machine |
| Who is speaking | pyannote community-1 | Always on your machine |
| Report, questions, titles | A language model | Your machine with **Ollama**, or online with OpenRouter if you choose it |

To write reports without anything leaving:

```bash
# Ollama on the same computer: https://ollama.com
ollama pull magistral        # 14 GB, wants about 16 GB of VRAM; a smaller model works, with weaker reports
```

or the Ollama that comes with Compose: put `OLLAMA_URL=http://ollama:11434` in `.env`, then

```bash
docker compose --profile ollama up --build -d
docker compose exec ollama ollama pull magistral
```

Leave `OPENROUTER_API_KEY` empty and there is nowhere else to go. The Hugging Face token is only used to download the speaker model, the first time.

With an OpenRouter key, the screen still asks **each time** who reads the text, with your own machine first. saidwhat never switches to the online service on its own: if Ollama is off, it says so. Without any language model, everything else works.

From Docker, the container reaches an Ollama on the host at `http://host.docker.internal:11434`. On Linux, Ollama must then listen beyond 127.0.0.1 (`OLLAMA_HOST=0.0.0.0`, and firewall it).

## The vocabulary

One list of names per subject: a client, a project, a company. Fill it by correcting a word in a text, or paste a glossary you already have (a Markdown table `heard | means`, a CSV, arrows, or one name per line).

A proposal is never applied by itself, and common words come with a warning: "cloud" may really be a cloud. Refuse the same one in two places and it stops asking.

## How it works

```
browser recorder (two tracks)  or  file (.mp3 .m4a .wav .mp4 .mkv …)
   │
   ▼
WhisperX transcribes ─► aligns each word ─► pyannote separates the voices
   │
   ▼
transcript.json            what the machine heard, never modified
   + review.json           your decisions, in order: this is what undo goes through
   + vocabulary            finds what is still to check, recomputed each time
   │
   ▼
the text on screen, the exports, the report (brief.json, each line with its evidence)
```

Everything is a plain file in `output/jobs/<job_id>/`. No database, no account, no telemetry.

## Requirements

- Linux with an **NVIDIA GPU** and a recent driver (8 GB+ of VRAM recommended for `large-v3`; smaller models work with less, set in `config.yaml`).
- **Docker** Engine 20.10+ with the Compose v2 plugin and the **NVIDIA Container Toolkit**, or Python 3.10+ and `ffmpeg` to run without Docker.
- A **Hugging Face token** for speaker diarization. Accept the model terms first:
  [speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1). Without it, transcription still works but speakers aren't detected.
- For reports: a local **[Ollama](https://ollama.com)**, or an [OpenRouter](https://openrouter.ai/keys) key (see [100 % local](#100--local)).

## Run without Docker

```bash
./setup.sh                  # creates venv/, installs requirements, creates .env
source venv/bin/activate
python -m uvicorn app.main:app --host 127.0.0.1 --port 8501
```

## Configuration

| Where | What |
|---|---|
| `.env` | `HF_TOKEN`, `OPENROUTER_API_KEY`, optional `OLLAMA_URL` (overrides `ai.ollama.url`) |
| `config.yaml` → `whisper` | model, device, compute type, **default transcription language** (`fr` / `en` / `auto`), diarization |
| `config.yaml` → `ai` | default OpenRouter model, Ollama URL and model |

## Patterns, through the API

Before the report existed, analyses were *patterns*: a prompt in `patterns/<name>/system.md`, an idea borrowed from [Fabric](https://github.com/danielmiessler/fabric), with an optional profile of who you are in `profiles/`. They are no longer on screen, except the analyses you already have, which stay readable under the report. They still run with `POST /api/jobs/{id}/analyze`. Each `pattern.yaml` names its provider: the three that say `openrouter` send the text online, and fall back to Ollama if that fails.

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
| `POST /api/jobs/{id}/retry` | Transcribe again a recording that failed |
| `GET /api/library` | The list, with what is left to check |
| `GET`, `POST /api/jobs/{id}/review` | Read the text and its doubts; add, undo or redo a decision (`rev` protects against two windows) |
| `PATCH /api/jobs/{id}/title`, `/speakers`, `/vocabulary` | Title, names of the voices, subject |
| `POST /api/jobs/{id}/report` | Write the report, or answer a `question`. `provider` is required: `ollama` or `openrouter` |
| `GET /api/jobs/{id}/markdown`, `/download/{txt\|srt\|json}`, `/audio` | Exports |
| `GET`, `POST /api/vocabularies`, `POST /api/vocabularies/{id}/terms` | Vocabularies |
| `GET /api/jobs/{id}/stream`, `POST /api/jobs/{id}/analyze`, `GET /api/patterns`, `/api/profiles` | Progress events and patterns |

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
app/main.py     upload, queue, files        app/workspace.py  review, vocabulary, report
app/words.py    finds misheard names         app/brief.py      report with evidence
app/static/     the interface, plain JavaScript, no build step
patterns/       analysis patterns (system.md + pattern.yaml)
profiles/       user profiles (YAML)
fixtures/       fictional sample transcripts (FR / EN)
tests/          pytest suite
transcribe.py   standalone CLI
DESIGN.md       first design document (French, partly superseded)
```

## Status and known limitations

- The Docker setup has been validated against the Compose spec but not yet smoke-tested end-to-end on a fresh GPU host. Please open an issue if `docker compose up` doesn't work for you.
- Transcription languages are limited to French and English (plus auto-detect) in the UI, although Whisper supports many more.
- **A wrong word that is an everyday one goes unnoticed**, unless the right one is in your vocabulary. A misunderstood sentence is never flagged. The sound rules are made for French first.
- The sound rules and the reports have been tried on short conversations. Long ones are read in several parts.
- Server logs are partly in French.

## License

[MIT](LICENSE). Built by [Pierre Lanoy](https://amnitech.xyz). The models have their own terms: accept those of pyannote on Hugging Face before use. The example's synthetic voices are UPMC voices, CC BY-SA 4.0 (`app/demo/CREDITS.txt`).
