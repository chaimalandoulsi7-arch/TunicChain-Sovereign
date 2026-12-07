"""Skill 1 - DarjaDialectParserSkill.

Turns a Tunisian Darja voice note / SMS (Arabic script, Arabizi "3/7/9" or French code-switching)
into a structured irrigation intent. Pipeline:
  1. optional speech-to-text (Groq Whisper) when an audio file is given;
  2. normalisation (Arabizi digits -> letters, diacritics, Eastern Arabic numerals);
  3. deterministic lexicon scoring (works offline, unit-testable);
  4. optional LLM refinement via an injected `llm_fn` (Groq llama-3.3 / Ollama) when confidence is low.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable, Literal, Optional

from pydantic import BaseModel, Field

from .base import BaseAgentSkill

Intent = Literal["REQUEST_IRRIGATION", "REPORT_LEAK", "CHECK_QUOTA", "REPORT_HEAT_STRESS", "STATUS", "UNKNOWN"]

EASTERN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
ARABIC_DIACRITICS = re.compile(r"[ً-ْـ]")

# Lexicon: each keyword is matched on the normalised (lower-case) transcript.
LEXICON: dict[str, list[str]] = {
    "REQUEST_IRRIGATION": [
        "nesgi", "nas9i", "nes9i", "sgaya", "s9aya", "irrigation", "arroser", "ma3a", "nheb el ma", "n7eb el ma",
        "nhib el ma", "7ell el vanne", "hell el vanne", "ouvrir", "vanne", "نسقي", "سقاية", "نحب الماء", "نحب الما",
        "حل الفانة", "افتح", "الماء", "سقي",
    ],
    "REPORT_LEAK": [
        "fuite", "tseyeb", "tsayeb", "yseyeb", "tuyau", "mkasser", "m9asser", "kassar", "tasrib", "fuit",
        "sar9a", "yesar9ou", "vol", "يسيب", "تسيب", "مكسور", "تسريب", "سرقة", "يسرقو", "الجعبة",
    ],
    "CHECK_QUOTA": [
        "9addech", "kaddech", "qaddech", "quota", "7a9i", "hakki", "7essa", "hessa", "7esti", "rest", "baqi",
        "ba9i", "قداش", "حقي", "حصة", "حصتي", "باقي", "الكوطة",
    ],
    "REPORT_HEAT_STRESS": [
        "chhili", "chehili", "sirocco", "s5ana", "skhana", "yebes", "yebsa", "chams", "jaf", "secheresse",
        "sécheresse", "شهيلي", "سخانة", "يابس", "يبست", "عطشانة", "جفاف",
    ],
    "STATUS": ["chnowa", "chniya", "7ala", "hala", "etat", "état", "status", "شنوة", "شنية", "الحالة", "كيفاش"],
}
URGENCY = ["taw", "tawa", "fissa", "urgent", "3ajel", "daruri", "توا", "فيسع", "عاجل", "ضروري", "!!"]
GOVERNORATES = {
    "Kasserine": ["kasserine", "gasrine", "9asrine", "القصرين"],
    "Sidi_Bouzid": ["sidi bouzid", "sidi bouzaiene", "سيدي بوزيد"],
    "Gafsa": ["gafsa", "9afsa", "قفصة"],
    "Kairouan": ["kairouan", "9irwan", "kirwan", "القيروان"],
}
NODE_CODE_RE = re.compile(r"\b([A-Za-z]{3})[-_ ]?(\d{3})\b")
VOLUME_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(m3|m³|metre cube|mètre cube|mitro|متر مكعب|متر|l|litre|litres|liter|لتر|ليتر)", re.I
)


class DarjaInput(BaseModel):
    text: Optional[str] = Field(default=None, description="SMS / transcript in Darja, Arabizi or French")
    audio_path: Optional[str] = Field(default=None, description="Path to a voice note (needs Groq Whisper)")
    default_governorate: Optional[str] = None


class DarjaOutput(BaseModel):
    transcript: str
    normalized: str
    intent: Intent
    confidence: float
    node_code: Optional[str] = None
    governorate: Optional[str] = None
    requested_volume_m3: Optional[float] = None
    urgent: bool = False
    scores: dict[str, int] = Field(default_factory=dict)
    method: str = "lexicon"


def normalize_darja(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).translate(EASTERN_DIGITS)
    t = ARABIC_DIACRITICS.sub("", t)
    t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة ", "ة ")
    return re.sub(r"\s+", " ", t.lower()).strip()


class DarjaDialectParserSkill(BaseAgentSkill[DarjaInput, DarjaOutput]):
    name = "DarjaDialectParserSkill"
    description = "Parse Tunisian Darja voice/SMS into an irrigation intent (intent, plot, volume, urgency)."
    InputModel = DarjaInput
    OutputModel = DarjaOutput

    def __init__(
        self,
        transcribe_fn: Callable[[str], str] | None = None,
        llm_fn: Callable[[str], dict] | None = None,
        llm_threshold: float = 0.5,
    ):
        self.transcribe_fn = transcribe_fn
        self.llm_fn = llm_fn
        self.llm_threshold = llm_threshold

    def run(self, data: DarjaInput) -> DarjaOutput:
        transcript = data.text or ""
        if data.audio_path:
            if not self.transcribe_fn:
                raise RuntimeError("audio given but no speech-to-text backend configured (set GROQ_API_KEY)")
            transcript = self.transcribe_fn(data.audio_path)
        if not transcript.strip():
            raise ValueError("empty Darja message")

        norm = normalize_darja(transcript)
        scores = {intent: sum(1 for kw in kws if kw in norm) for intent, kws in LEXICON.items()}
        best = max(scores, key=scores.get)
        total = sum(scores.values())
        intent: Intent = best if scores[best] > 0 else "UNKNOWN"
        confidence = 0.0 if total == 0 else round(min(0.97, 0.45 + 0.5 * scores[best] / total + 0.05 * scores[best]), 3)

        node_code = None
        m = NODE_CODE_RE.search(transcript)
        if m:
            node_code = f"{m.group(1).upper()}-{m.group(2)}"

        governorate = data.default_governorate
        for gov, aliases in GOVERNORATES.items():
            if any(a in norm for a in aliases):
                governorate = gov
                break

        volume = None
        vm = VOLUME_RE.search(norm)
        if vm:
            qty = float(vm.group(1).replace(",", "."))
            unit = vm.group(2).lower()
            volume = qty / 1000.0 if unit in {"l", "litre", "litres", "liter", "لتر", "ليتر"} else qty

        out = DarjaOutput(
            transcript=transcript, normalized=norm, intent=intent, confidence=confidence, node_code=node_code,
            governorate=governorate, requested_volume_m3=volume, urgent=any(u in norm for u in URGENCY), scores=scores,
        )

        if self.llm_fn and confidence < self.llm_threshold:
            try:
                refined = self.llm_fn(transcript) or {}
                if refined.get("intent") in LEXICON or refined.get("intent") == "UNKNOWN":
                    out.intent = refined["intent"]
                    out.confidence = float(refined.get("confidence", 0.7))
                    out.node_code = refined.get("node_code") or out.node_code
                    out.requested_volume_m3 = refined.get("requested_volume_m3") or out.requested_volume_m3
                    out.method = "lexicon+llm"
            except Exception:  # LLM is best-effort
                out.method = "lexicon (llm failed)"
        return out
