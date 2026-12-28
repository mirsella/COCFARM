"""Optional: a local AI model, run by Ollama.

It explains what went wrong (Settings → Help → Explain: the log,
scrubbed of player names and other personal details first, as for a bug
report), changes settings from a sentence (``farmbot/aicommand.py``) and
suggests what to do next between rounds (``farmbot/aiadvice.py``). All go
to the Ollama server set in ``ai.ollama_url`` (this PC by default).
Nothing in farming waits on it or needs it: without Ollama the bot works
just the same.
"""

from __future__ import annotations

import http.client
import json
import logging
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from farmbot import __version__

log = logging.getLogger(__name__)

LIST_TIMEOUT = 5  # seconds to list the models
ANSWER_TIMEOUT = 300  # a local model on a slow PC takes its time
LOG_BUDGET = 12_000  # characters of log sent: fits a small model's context
CONTEXT = 8192  # tokens asked for (Ollama's default is smaller)

SYSTEM = (
    "You help people use COCFARM, a Windows program that plays Clash of Clans on an Android emulator "
    "(BlueStacks, LDPlayer or MuMu Player) through ADB: it finds buttons by comparing the screen with small "
    "pictures, reads numbers from the screen, searches for bases, attacks, collects and upgrades. You are given "
    "its report: the emulator, the settings, a summary of errors and warnings, and the newest log lines. "
    "Explain in plain words, for someone who isn't a programmer: what went wrong, the likely cause, and what "
    "they can try (in COCFARM's settings, the emulator or the game). Say when the log doesn't show enough to "
    "tell. Be short: a few sentences, then at most five steps. Don't invent settings or menus.")


class AIError(Exception):
    """Ollama couldn't be reached or didn't answer: the message says what to do."""


NOT_OLLAMA = "That address doesn't answer like Ollama"


MAX_ANSWER = 2_000_000  # bytes: an answer is JSON text; more than this is not Ollama talking


def _url(base: str, path: str) -> str:
    base = (base or "").strip().rstrip("/") or "http://localhost:11434"
    if "://" not in base:
        base = "http://" + base
    parsed = urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AIError("The Ollama address must be an http:// or https:// address")
    if (parsed.hostname or "").lower() == "localhost":
        # Windows tries ::1 first, where Ollama doesn't listen: every question waited 2 to 21 s for nothing
        # (live, 24 Dec), longer than a battle gives a plan or an order.
        base = base.replace(parsed.netloc, "127.0.0.1" + (f":{parsed.port}" if parsed.port else ""), 1)
    return base + path


def _call(base: str, path: str, body: dict | None, timeout: float) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(_url(base, path), data=data, headers={
        "Content-Type": "application/json", "User-Agent": f"COCFARM/{__version__}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(MAX_ANSWER + 1)
            if len(body) > MAX_ANSWER:
                raise AIError(NOT_OLLAMA)
            answer = json.loads(body or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            said = json.loads(exc.read(MAX_ANSWER + 1) or b"{}")
        except ValueError:
            said = {}
        said = said.get("error", "") if isinstance(said, dict) else ""
        raise AIError(f"Ollama said: {said or exc.reason}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise AIError("Ollama isn't answering: start it (the Ollama app), or check the address") from exc
    except (ValueError, http.client.HTTPException) as exc:  # (not JSON, or not even HTTP)
        raise AIError(NOT_OLLAMA) from exc
    if not isinstance(answer, dict):
        raise AIError(NOT_OLLAMA)
    return answer


def models(base: str) -> list[str]:
    """The models Ollama has downloaded, e.g. ["gemma3:4b", "qwen3:8b"]."""
    answer = _call(base, "/api/tags", None, LIST_TIMEOUT)
    return sorted(m.get("name", "") for m in answer.get("models", []) if m.get("name"))


# The models that read settings best (tests/compare_sentences.py, right of 28
# sentences nothing was tuned on, 24 Dec 2026): 25, 24, 19 (but no wrong change), 21 (5 wrong changes).
BEST_MODELS = ("qwen3-vl:8b", "qwen3.5:4b", "gemma3:4b", "granite4.1:3b")


def pick_model(base: str, wanted: str, in_battle: bool = False) -> str:
    """The model to use: ``wanted`` if set, else the best tested one Ollama
    has, else its first. ``in_battle``: always its first (how soon the
    tested ones answer there isn't measured)."""
    if wanted.strip():
        return wanted.strip()
    found = models(base)
    if not found:
        raise AIError("Ollama has no model yet: download one first, e.g. \"ollama pull qwen3.5:4b\"")
    best = [m for b in BEST_MODELS for m in found if m == b or m.startswith(b + "-")]  # ("qwen3.5:4b-q4_K_M")
    return best[0] if best and not in_battle else found[0]


_THINKERS: dict[tuple[str, str], bool] = {}
NO_THOUGHTS = "<think>\n\n</think>\n\n"  # (an answer begun with its thoughts over: none are had)
KEEP_LOADED = "30m"  # the model stays in memory between questions this long


def thinks(base: str, model: str) -> bool:
    """The model thinks before it answers (Qwen3, DeepSeek-R1...): slow
    (a minute and more), so its answer is begun for it, thoughts over."""
    key = (base, model)
    if key not in _THINKERS:
        try:
            shown = _call(base, "/api/show", {"model": model}, LIST_TIMEOUT)
            _THINKERS[key] = "thinking" in (shown.get("capabilities") or [])
        except AIError:
            return False  # (not known: asked again next time)
    return _THINKERS[key]


def chat(base: str, model: str, messages: list[dict], timeout: float, json_answer: bool | dict = False,
         context: int = CONTEXT, temperature: float = 0.1) -> str:
    """The model's answer to ``messages`` (Ollama's /api/chat), its
    thoughts, if any, left out. ``json_answer``: True for any JSON, or the
    JSON schema the answer must keep to (it can't say anything else then)."""
    if thinks(base, model):
        messages = [*messages, {"role": "assistant", "content": NO_THOUGHTS}]
    body = {"model": model, "stream": False, "think": False, "keep_alive": KEEP_LOADED,
            "options": {"num_ctx": context, "temperature": temperature}, "messages": messages}
    if json_answer:
        body["format"] = "json" if json_answer is True else json_answer
    began = time.monotonic()
    try:
        answer = _call(base, "/api/chat", body, timeout)
    except AIError as exc:
        left = timeout - (time.monotonic() - began)
        if "unexpectedly stopped" not in str(exc) or left < timeout / 2:
            raise
        log.info("%s: asking once more", exc)  # (Ollama starts the model anew by itself)
        answer = _call(base, "/api/chat", body, left)
    text = ((answer.get("message") or {}).get("content") or "").strip()
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1].strip()
    if not text:
        raise AIError(f"{model} gave no answer")
    return text


def explain(base: str, model: str, report: str) -> str:
    """What went wrong: what COCFARM knows for certain from the report
    (``farmbot/knownfixes.py``), then what the model makes of it (see
    SYSTEM). Known problems are told without the model too."""
    from farmbot import knownfixes

    found = knownfixes.find(report)
    question = "What went wrong, and what should I try?\n\n" + report
    if found:
        question += ("\n\nThe player has already been told this, which is certain:\n" + knownfixes.told(found)
                     + "\n\nDon't repeat it. Say only what else the log shows went wrong, or that it shows nothing else.")
    try:
        model = pick_model(base, model)
        log.info("Asking %s (Ollama) about the log", model)
        answer = chat(base, model, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}],
                      ANSWER_TIMEOUT, temperature=0.2)
    except AIError as exc:
        if not found:
            raise
        log.info("The AI didn't answer (%s): the known problems are told", exc)
        return knownfixes.told(found)
    return f"{knownfixes.told(found)}\n\n{answer}" if found else answer


def json_object(text: str) -> dict | None:
    """The JSON object in a model's answer (any words round it left out), or None."""
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if start >= 0 else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
