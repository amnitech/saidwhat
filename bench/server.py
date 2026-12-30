"""The page where someone listens and decides. Standard library only."""
import io
import json
import os
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from audio import RESULTS, terms
from compare import choices, report, voice_cards, word_cards

ANSWERS = RESULTS / "answers.json"
_lock = threading.Lock()


def folders() -> list[Path]:
    return sorted(p for p in RESULTS.iterdir() if (p / "audio.wav").exists())


def answers() -> dict:
    return json.loads(ANSWERS.read_text(encoding="utf-8")) if ANSWERS.exists() else {}


def cards() -> list[dict]:
    """What the page shows. Which engine wrote what never leaves the server."""
    names, known, out = terms(), answers(), []
    for n, folder in enumerate(folders()):
        voices = voice_cards(folder)
        out.append({
            "call": n, "name": folder.name,
            "words": [{"id": c["id"], "s": c["s"], "e": c["e"], "before": c["before"], "after": c["after"],
                       "choices": choices(c), "answer": known.get(c["id"])} for c in word_cards(folder, names)],
            "samples": voices["samples"],
            "voices": [{"id": c["id"], "s": c["s"], "e": c["e"], "answer": known.get(c["id"])} for c in voices["cards"]],
        })
    return out


def clip(call: int, start: float, end: float) -> bytes:
    with wave.open(str(folders()[call] / "audio.wav")) as f:
        rate, total = f.getframerate(), f.getnframes()
        a = min(total, max(0, int(start * rate)))
        b = min(total, max(a, int(min(end, start + 40) * rate)))
        f.setpos(a)
        frames = f.readframes(b - a)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(frames)
    return out.getvalue()


class Page(BaseHTTPRequestHandler):
    def _send(self, body: bytes, kind: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status: int = 200) -> None:
        self._send(json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def do_GET(self) -> None:
        url = urlparse(self.path)
        ask = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == "/":
                self._send((Path(__file__).parent / "page.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/cards":
                self._json(cards())
            elif url.path == "/clip":
                self._send(clip(int(ask["call"]), float(ask["s"]), float(ask["e"])), "audio/wav")
            elif url.path == "/report":
                self._json(report(folders(), terms(), answers()))
            else:
                self._json({"error": "introuvable"}, 404)
        except (KeyError, ValueError, IndexError) as exc:
            self._json({"error": str(exc)}, 400)

    def do_POST(self) -> None:
        if self.headers.get("Content-Type") != "application/json":
            return self._json({"error": "JSON attendu"}, 415)
        try:
            data = json.loads(self.rfile.read(min(int(self.headers["Content-Length"]), 20_000)))
            key = str(data["id"])
            kept = {k: str(data[k])[:500] for k in ("text", "who") if data.get(k) is not None}
            if data.get("skip"):
                kept = {"skip": True}
        except (KeyError, TypeError, ValueError):
            return self._json({"error": "réponse illisible"}, 400)
        with _lock:
            known = answers()
            known[key] = kept
            draft = ANSWERS.with_suffix(".tmp")
            draft.write_text(json.dumps(known, ensure_ascii=False, indent=1), encoding="utf-8")
            draft.replace(ANSWERS)
        self._json({"ok": True})

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT") or 8502)
    print("\n   Prêt : http://localhost:8502\n", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Page).serve_forever()
