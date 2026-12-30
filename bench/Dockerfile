# The candidates need Python 3.11 and a recent huggingface-hub, which WhisperX refuses.
FROM pytorch/pytorch:2.14.1-cuda12.6-cudnn9-runtime
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN uv pip install --system --break-system-packages --no-cache -r requirements.txt
ENV PYTHONUNBUFFERED=1
WORKDIR /bench
