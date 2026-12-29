"""Async streaming HTTP client for OpenRouter chat completions.

OpenAI-compatible SSE: yields incremental text deltas from a one-shot
completion. Symmetric to ollama_runner.py.
"""
from __future__ import annotations

import json
import os
from typing import AsyncIterator

import httpx

DEFAULT_OPENROUTER_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "anthropic/claude-sonnet-4.6"


async def stream_openrouter(
    user_prompt: str,
    system_prompt: str,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_OPENROUTER_URL,
    api_key: str | None = None,
    timeout: float = 300.0,
    max_tokens: int | None = None,
) -> AsyncIterator[str]:
    """Yield incremental text deltas from an OpenRouter chat completion.

    Raises RuntimeError on a missing key, a network or API error, and on an
    answer that is empty or cut: a partial answer must never pass for a full one.
    """
    key = api_key or os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError(
            "OPENROUTER_API_KEY introuvable. Définis-la dans .env ou "
            "exporte-la avant de lancer le serveur."
        )

    url = f"{base_url.rstrip('/')}/chat/completions"
    payload: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": True,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/amnitech/saidwhat",
        "X-Title": "saidwhat",
    }

    finish: str | None = None
    got_text = False
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as response:
                if response.status_code != 200:
                    body = await response.aread()
                    raise RuntimeError(
                        f"OpenRouter API error {response.status_code}: "
                        f"{body.decode('utf-8', errors='replace')[:500]}"
                    )
                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[len("data:"):].strip()
                    if data == "[DONE]":
                        finish = finish or "stop"
                        break
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError as exc:
                        raise RuntimeError("Réponse illisible de OpenRouter.") from exc
                    if event.get("error"):
                        err = event["error"]
                        message = err.get("message") if isinstance(err, dict) else err
                        raise RuntimeError(f"OpenRouter a interrompu la réponse : {message}")
                    choices = event.get("choices") or []
                    if not choices:
                        continue
                    finish = choices[0].get("finish_reason") or finish
                    delta = choices[0].get("delta") or {}
                    chunk = delta.get("content")
                    if chunk:
                        got_text = True
                        yield chunk
    except httpx.ConnectError as exc:
        raise RuntimeError(
            f"Impossible de se connecter à OpenRouter ({base_url})."
        ) from exc
    except httpx.TimeoutException as exc:
        raise RuntimeError("OpenRouter n'a pas répondu à temps.") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Connexion à OpenRouter perdue ({type(exc).__name__}).") from exc

    if finish == "length":
        raise RuntimeError("Réponse coupée : limite de longueur du modèle atteinte.")
    if finish is None or finish in ("error", "content_filter"):
        raise RuntimeError(f"Réponse d'OpenRouter interrompue ({finish or 'fin manquante'}).")
    if not got_text:
        raise RuntimeError("OpenRouter a renvoyé une réponse vide.")
