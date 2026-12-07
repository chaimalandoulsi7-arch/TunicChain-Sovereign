"""LLM backends: Groq (llama-3.3-70b + whisper-large-v3) or local Ollama, with an offline fallback.

LLM_PROVIDER=groq|ollama|offline. In offline mode (or on any LLM error) the agent uses deterministic
fallbacks so the demo and the test-suite run without network or API keys.
"""
from __future__ import annotations

import json
import logging
import re

from django.conf import settings

log = logging.getLogger(__name__)
_MODEL = None


def provider() -> str:
    p = settings.TUNIC["LLM_PROVIDER"]
    if p == "groq" and not settings.TUNIC["GROQ_API_KEY"]:
        return "offline"
    return p


def chat_model():
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    p = provider()
    if p == "groq":
        from langchain_groq import ChatGroq

        _MODEL = ChatGroq(model=settings.TUNIC["GROQ_MODEL"], api_key=settings.TUNIC["GROQ_API_KEY"], temperature=0.1, timeout=30)
    elif p == "ollama":
        from langchain_ollama import ChatOllama

        _MODEL = ChatOllama(model=settings.TUNIC["OLLAMA_MODEL"], base_url=settings.TUNIC["OLLAMA_BASE_URL"], temperature=0.1)
    return _MODEL


def model_name() -> str:
    p = provider()
    return {"groq": f"groq:{settings.TUNIC['GROQ_MODEL']}", "ollama": f"ollama:{settings.TUNIC['OLLAMA_MODEL']}"}.get(p, "offline-deterministic")


def _extract_json(text: str):
    m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
    return json.loads(m.group(1)) if m else None


def ask_json(system: str, user: str):
    """Return parsed JSON from the LLM, or None (offline / failure)."""
    m = chat_model()
    if m is None:
        return None
    try:
        resp = m.invoke([("system", system + "\nRespond with JSON only."), ("user", user)])
        return _extract_json(resp.content)
    except Exception as exc:
        log.warning("LLM JSON call failed: %s", exc)
        return None


def ask_text(system: str, user: str) -> str | None:
    m = chat_model()
    if m is None:
        return None
    try:
        return m.invoke([("system", system), ("user", user)]).content.strip()
    except Exception as exc:
        log.warning("LLM text call failed: %s", exc)
        return None


def darja_llm_fn(text: str) -> dict:
    """Used by DarjaDialectParserSkill when the lexicon is unsure."""
    return ask_json(
        "You parse Tunisian Darja (Arabic script, Arabizi with 3/7/9, French code-switching) farmer messages for a water "
        "cooperative. Intents: REQUEST_IRRIGATION, REPORT_LEAK, CHECK_QUOTA, REPORT_HEAT_STRESS, STATUS, UNKNOWN. "
        'Return {"intent":..., "confidence":0-1, "node_code": "ABC-123" or null, "requested_volume_m3": number or null}.',
        text,
    ) or {}


def transcribe_audio(path: str) -> str:
    """Groq Whisper speech-to-text for Darja voice notes."""
    if not settings.TUNIC["GROQ_API_KEY"]:
        raise RuntimeError("GROQ_API_KEY required for voice notes")
    from groq import Groq

    client = Groq(api_key=settings.TUNIC["GROQ_API_KEY"])
    with open(path, "rb") as f:
        out = client.audio.transcriptions.create(file=(path, f.read()), model=settings.TUNIC["GROQ_WHISPER_MODEL"], language="ar")
    return out.text
