"""Async streaming HTTP client for Ollama API.

Symmetric to openrouter_runner.py — yields incremental text chunks from a
one-shot Ollama generation via NDJSON streaming.
"""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

DEFAULT_OLLAMA_URL = "http://localhost:11434"


async def stream_ollama(
    user_prompt: str,
    system_prompt: str,
    model: str = "magistral",
    base_url: str = DEFAULT_OLLAMA_URL,
    timeout: float = 300.0,
    json_answer: bool = False,
    context: int | None = None,
) -> AsyncIterator[str]:
    """Yield incremental text deltas from an Ollama /api/generate call.

    Raises RuntimeError on a network or API error, and on an answer that is
    empty or cut: a partial answer must never pass for a full one.
    """
    url = f"{base_url.rstrip('/')}/api/generate"
    payload = {
        "model": model,
        "system": system_prompt,
        "prompt": user_prompt,
        "stream": True,
    }
    if json_answer:
        payload["format"] = "json"
    if context:
        payload["options"] = {"num_ctx": context, "temperature": 0.2}

    finished = False
    reason: str | None = None
    got_text = False
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout)) as client:
            async with client.stream("POST", url, json=payload) as response:
                if response.status_code != 200:
                    body = await response.aread()
                    raise RuntimeError(
                        f"Ollama API error {response.status_code}: "
                        f"{body.decode('utf-8', errors='replace')[:500]}"
                    )
                async for raw_line in response.aiter_lines():
                    if not raw_line.strip():
                        continue
                    try:
                        event = json.loads(raw_line)
                    except json.JSONDecodeError as exc:
                        raise RuntimeError("Réponse illisible de Ollama.") from exc
                    if event.get("error"):
                        raise RuntimeError(f"Ollama a interrompu la réponse : {event['error']}")
                    chunk = event.get("response", "")
                    if chunk:
                        got_text = True
                        yield chunk
                    if event.get("done", False):
                        finished, reason = True, event.get("done_reason")
                        break
    except httpx.ConnectError as exc:
        raise RuntimeError(
            f"Impossible de se connecter à Ollama ({base_url}). "
            f"Vérifie que le serveur est lancé : ollama serve"
        ) from exc
    except httpx.TimeoutException as exc:
        raise RuntimeError("Ollama n'a pas répondu à temps.") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Connexion à Ollama perdue ({type(exc).__name__}).") from exc

    if not finished:
        raise RuntimeError("Réponse d'Ollama interrompue avant la fin.")
    if reason == "length":
        raise RuntimeError("Réponse coupée : limite de longueur du modèle atteinte.")
    if not got_text:
        raise RuntimeError("Ollama a renvoyé une réponse vide.")
