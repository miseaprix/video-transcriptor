# Transcribe — local video transcription

Self-hosted web app that turns a meeting recording into a **playable video, a timestamped
transcript, TXT and SRT files**, kept in a persistent library. Whisper runs on your machine: no
cloud transcription API. An AI model of your choice, for example your own Ollama, can then write
a summary, list actions and decisions, and answer questions about the meeting.

The user interface is in French. The full documentation is in French: [README.md](README.md).

> **No built-in authentication.** Anyone who can reach the app can read, import and delete every
> transcript. Keep it on your machine or private network, or put it behind a reverse proxy that
> requires a login.

![Home](docs/screenshots/01-home.png)

## Features

- Import by **upload** (drag and drop) or **YouTube URL** (validated server side, `yt-dlp`).
- Real media checks with **FFprobe**; FFmpeg prepares a browser-friendly MP4 (no re-encoding when
  the file is already H.264/AAC, hardware encoder when available).
- Persistent asynchronous pipeline (upload → checks → 16 kHz audio → Whisper → save), with
  **WebSocket** progress: you can close the page, the backend keeps going.
- Automatic engine choice: `faster-whisper` + **CUDA** on NVIDIA, `mlx-whisper` on **Apple
  Silicon**, `faster-whisper` on CPU otherwise.
- Synchronised player and **waveform**: click a timestamp to seek, active segment highlighted.
- Custom **vocabulary** for names and technical terms.
- **Speaker separation** on the device (sherpa-onnx): who speaks in each passage, names, merges,
  corrections.
- **AI tabs**: summary, actions & decisions, chat with clickable timestamps, using Ollama or any
  OpenAI-compatible server.
- **Folders**, optionally linked to an Open WebUI knowledge base so the chat can use previous
  meetings of the same folder.
- TXT / SRT export, full-text search, duplicate detection, light and dark themes, configurable
  branding.

## Quick start with Docker

CPU:

```bash
cp .env.example .env        # optional, every variable has a default
docker compose up -d --build
# http://localhost:8080
```

NVIDIA GPU (needs the NVIDIA Container Toolkit on the host):

```bash
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi   # check the host first
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
curl http://localhost:8080/health/whisper
```

Data (SQLite database, media, Hugging Face models) lives in `DATA_PATH` (`./data` by default,
`/data` in the container) and survives updates.

For Unraid or another NVIDIA host, `deploy/unraid/compose.example.yml` builds the same images
with media in a separate folder and a hardened container:

```bash
DATA_PATH=/mnt/user/appdata/transcribe MEDIA_PATH=/mnt/user/transcribe/media \
  docker compose -f deploy/unraid/compose.example.yml up -d --build
```

## Native on a Mac (Apple Silicon)

Docker cannot use the Apple GPU, so on a Mac the app runs natively to get `mlx-whisper`.

```bash
brew install uv node ffmpeg
./scripts/deploy.sh          # or: make deploy
```

The script builds the app from the local sources, starts it (port 8090 by default, listening on
`127.0.0.1` only), waits until it is healthy and prints the URL and the Whisper engine. Run it again
after each change; `./scripts/deploy.sh enable` starts it automatically at login (launchd), and
`./scripts/deploy.sh --help` lists every option. On Linux the same script uses Docker.

Development mode (Vite on port 5173, API on 8000):

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r backend/requirements-dev.txt
.venv/bin/python backend/app/services/voice_models.py data/voice-models   # speaker models
(cd frontend && npm ci)
make dev
```

Checks: `make test` (pytest, typecheck, frontend tests) and `make lint` (Ruff, typecheck).

## Configuration

Every variable is optional and documented in `.env.example`. The most useful ones:

| Variable | Default | Purpose |
|---|---|---|
| `APP_PORT` | `8080` (Docker), `8090` (native) | Web port; `127.0.0.1:8080` keeps it local |
| `DATA_PATH` | `./data` | Host folder for the database, media and models |
| `WHISPER_ENGINE` | `auto` | `auto`, `faster-whisper`, `mlx-whisper` |
| `WHISPER_MODEL` | `auto` | e.g. `large-v3`, `large-v3-turbo`, `medium` |
| `WHISPER_LANGUAGE` | `auto` | Force a language (`fr`, `en`, …) |
| `WHISPER_COMPUTE_TYPE` | `auto` | e.g. `float16`, `int8_float16` |
| `MAX_FILE_SIZE_MB` / `MAX_DURATION_MINUTES` | `2048` / `180` | Upload limits |
| `MAX_YOUTUBE_HEIGHT` | `1080` | Downloaded YouTube resolution |
| `YOUTUBE_COOKIES_FILE` | empty | `yt-dlp` cookies, if YouTube asks for them |
| `DATABASE_URL` | SQLite in `/data` | Any SQLAlchemy URL (PostgreSQL supported) |
| `CORS_ORIGINS` | `http://localhost:8080` | Address used in the browser |
| `APP_NAME`, `BRAND_*` | Transcribe, purple | Branding |
| `LOG_LEVEL` / `LOG_JSON` | `INFO` / `true` | Structured logs |

## AI settings (Ollama or OpenAI-compatible)

Nothing is sent anywhere until you add a server in **Réglages IA** (AI settings). Each profile has a
name, a provider (Ollama or OpenAI-compatible), a URL, an optional API key, a model and a context
size. One profile is active; each of the three modes (summary, actions & decisions, chat) can follow
it or use its own. Only the transcript text is sent, and only when you start an AI feature.

With Ollama on the same Mac:

```bash
brew install ollama
brew services start ollama          # http://127.0.0.1:11434
ollama pull gemma4:12b
```

Then create a profile with the URL `http://127.0.0.1:11434` (or the address of your Ollama server)
and pick the model in the list. A 16,384-token context is a good default. API keys are stored in
`DATA_PATH/ai-secrets.json`, never shown again and never logged.

## YouTube: rights and responsibility

YouTube import relies on `yt-dlp`. YouTube's terms of service restrict downloading videos. Only
import content you own or are authorised to use, and comply with the law of your country; you are
solely responsible for how you use this feature. If you provide cookies, use a dedicated account and
never share the file. Meetings contain personal data: inform the participants and get their consent
before recording and transcribing them.

## Support

Personal project, **provided as is, without support or warranty**. Issues and suggestions are
welcome, with no commitment to answer.

## License and credits

Transcribe is released under the **MIT License** (© 2026 MSKEYS CONSULTING), see [LICENSE](LICENSE).
It relies on third-party projects, not included in this repository, each under its own license:
[Whisper](https://github.com/openai/whisper) via
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) and
[mlx-whisper](https://github.com/ml-explore/mlx-examples) (MIT; models downloaded on first use),
[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0),
[pyannote segmentation 3.0](https://huggingface.co/pyannote/segmentation-3.0) (MIT, ONNX export by
sherpa-onnx), [WeSpeaker](https://github.com/wenet-e2e/wespeaker) ResNet34 trained on VoxCeleb
(Apache-2.0 code, CC BY 4.0 data), [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense),
[FFmpeg](https://ffmpeg.org) (LGPL/GPL depending on the build), and the Inter and Manrope fonts
(SIL Open Font License 1.1). Other dependencies use permissive licenses (MIT, BSD, ISC, Apache-2.0);
`psycopg` is LGPL-3.0.
