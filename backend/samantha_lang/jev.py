"""TypeSafe AI Jev ("System One") decision layer for material triage & personalized segment selection.

Supports both:
- TypeSafe AI official endpoint (`TYPESAFE_API_KEY` -> https://api.typesafe.ai/v1/systemone)
- OpenRouter Decisions endpoint (`OPENROUTER_API_KEY` -> https://openrouter.ai/api/alpha/decisions)

When neither key is configured, `JevClient.available` is False and the pipeline gracefully
falls back to Samantha's existing Gemini curation without errors.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

CEFR_LEVELS: tuple[str, ...] = ("A1", "A2", "B1", "B2", "C1", "C2")
RECIPE_NAMES: tuple[str, ...] = (
    "textbook_adaptive",
    "dialogue_shadow",
    "reading_passage",
    "vocab_drill",
)

_LANG_DISPLAY: dict[str, str] = {
    "de": "German",
    "en": "English",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "da": "Danish",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
}


@dataclass
class JevTriageDecision:
    has_target_content: float
    needs_chapter_slicing: float
    needs_llm_cleanup: float
    transform_recipe: str
    recipe_confidence: float
    cefr_level: str
    recommended_drill_mode: str
    latency_ms: int
    provider: str


@dataclass
class JevSegmentScore:
    index: int
    text: str
    is_junk_or_sponsor: float
    is_speakable: float
    pedagogical_value: float
    learner_fit: float
    combined_score: float
    keep: bool


@dataclass
class JevSelectionResult:
    triage: JevTriageDecision
    selected_text: str
    kept_segments: int
    dropped_segments: int
    total_segments: int
    fast_path_skip_llm: bool
    rejected: bool = False
    rejection_reason: str = ""
    note: str = ""


def _parse_noul(answers: dict[str, Any], key: str, default: float = 0.5) -> float:
    item = answers.get(key)
    if isinstance(item, (int, float)):
        return max(0.0, min(1.0, float(item)))
    if isinstance(item, dict):
        for field in ("noul", "probability", "value", "score"):
            val = item.get(field)
            if isinstance(val, (int, float)):
                return max(0.0, min(1.0, float(val)))
    return default


def _parse_choice(
    answers: dict[str, Any],
    key: str,
    valid: tuple[str, ...],
    default: str,
) -> tuple[str, float]:
    item = answers.get(key)
    if isinstance(item, str) and item in valid:
        return item, 0.8
    if isinstance(item, dict):
        choice = str(item.get("choice") or item.get("value") or "").strip()
        conf = item.get("confidence")
        if not isinstance(conf, (int, float)):
            probs = item.get("probabilities")
            if isinstance(probs, dict) and choice in probs and isinstance(probs[choice], (int, float)):
                conf = float(probs[choice])
            else:
                conf = 0.75
        if choice in valid:
            return choice, max(0.0, min(1.0, float(conf)))
    return default, 0.5


def _parse_score_01(answers: dict[str, Any], key: str, num_levels: int, default: float = 0.5) -> float:
    """Normalize a Jev Score response to [0.0, 1.0]."""
    item = answers.get(key)
    raw: float | None = None
    legend_len = 0
    if isinstance(item, (int, float)):
        raw = float(item)
    elif isinstance(item, dict):
        legend = item.get("legend")
        if isinstance(legend, dict) and len(legend) >= 2:
            legend_len = len(legend)
        for field in ("score", "expected_value", "value"):
            val = item.get(field)
            if isinstance(val, (int, float)):
                raw = float(val)
                break
    if raw is None:
        return default
    # TypeSafe AI native Score returns expected index in [0, len(legend) - 1] alongside a `legend` dict
    if legend_len >= 2:
        return max(0.0, min(1.0, raw / float(legend_len - 1)))
    if 0.0 <= raw <= 1.0:
        return raw
    if num_levels > 1 and 0.0 <= raw <= float(num_levels - 1):
        return raw / float(num_levels - 1)
    if num_levels > 1 and 1.0 <= raw <= float(num_levels):
        return (raw - 1.0) / float(num_levels - 1)
    return max(0.0, min(1.0, raw))


def _score_to_cefr(score_01: float) -> str:
    idx = round(max(0.0, min(1.0, score_01)) * (len(CEFR_LEVELS) - 1))
    return CEFR_LEVELS[idx]


def split_into_candidate_segments(raw_text: str, *, target_chars: int = 900, max_segments: int = 24) -> list[str]:
    """Partition raw material (chapter, YouTube transcript, article) into coherent scoring windows."""
    cleaned = re.sub(r"\r\n?", "\n", raw_text).strip()
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    if len(paragraphs) <= 1:
        # Single-block transcript (e.g., auto-generated YouTube captions) -> split on lines or sentences
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        if len(lines) > 1:
            paragraphs = lines
        else:
            paragraphs = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", cleaned) if s.strip()]

    segments: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for part in paragraphs:
        if buf and buf_len + len(part) > target_chars:
            segments.append("\n".join(buf))
            buf = [part]
            buf_len = len(part)
        else:
            buf.append(part)
            buf_len += len(part) + 1
    if buf:
        segments.append("\n".join(buf))

    if len(segments) <= max_segments:
        return segments

    # Uniformly downsample across the full document so we never ignore the second half of a video/chapter
    step = len(segments) / max_segments
    return [segments[min(len(segments) - 1, int(i * step))] for i in range(max_segments)]


class JevClient:
    """Async client for TypeSafe AI's Jev System-1 decision model (direct or via OpenRouter)."""

    def __init__(
        self,
        *,
        api_key: str,
        endpoint: str,
        model: str,
        provider: str,
        timeout_s: float = 12.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.endpoint = endpoint.strip()
        self.model = model.strip()
        self.provider = provider
        self.timeout_s = timeout_s
        self._transport = transport

    @classmethod
    def from_settings(cls, settings: Any) -> JevClient | None:
        if not getattr(settings, "jev_available", False):
            return None
        api_key = settings.typesafe_api_key or settings.openrouter_api_key
        return cls(
            api_key=api_key,
            endpoint=settings.jev_active_endpoint,
            model=settings.jev_active_model,
            provider=settings.jev_provider,
        )

    @property
    def available(self) -> bool:
        return bool(self.api_key and self.endpoint and self.model)

    async def decide(
        self,
        *,
        state: dict[str, Any] | str,
        questions: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, Any] | None, int]:
        """Run a single parallel Jev System-1 decision pass. Returns (answers_dict, latency_ms)."""
        if not self.available:
            return None, 0
        payload = {
            "model": self.model,
            "state": state,
            "questions": questions,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s, transport=self._transport) as client:
                resp = await client.post(self.endpoint, json=payload, headers=headers)
                resp.raise_for_status()
                body = resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Jev decision call failed (%s): %s", self.provider, exc)
            return None, int((time.monotonic() - t0) * 1000)

        latency_ms = int((time.monotonic() - t0) * 1000)
        if not isinstance(body, dict):
            return None, latency_ms
        answers = body.get("answers")
        if isinstance(answers, dict):
            return answers, latency_ms
        # Also support SDK-shaped responses with top-level nouls/choices/scores
        merged: dict[str, Any] = {}
        for bucket in ("nouls", "choices", "scores"):
            sub = body.get(bucket)
            if isinstance(sub, dict):
                merged.update(sub)
        return (merged or None), latency_ms

    async def triage_material(
        self,
        sample_text: str,
        *,
        source_kind: str,
        target_lang: str,
        learner_cefr: str = "B1",
        weak_spots: list[str] | None = None,
        due_vocab: list[str] | None = None,
    ) -> JevTriageDecision | None:
        lang_name = _LANG_DISPLAY.get(target_lang.lower(), target_lang.upper())
        state = {
            "source_kind": source_kind,
            "target_language": lang_name,
            "learner_cefr": learner_cefr,
            "learner_weak_spots": (weak_spots or [])[:8],
            "due_vocab": (due_vocab or [])[:8],
            "sample_text": sample_text[:6000],
        }
        questions = {
            "has_target_content": {
                "type": "noul",
                "instructions": (
                    f"Does this source contain authentic {lang_name} sentences, dialogue, vocabulary, "
                    f"OR a structured {lang_name} grammar/language lesson explained in English "
                    f"(even if auto-captions have minor phonetic typos on {lang_name} words), "
                    f"rather than unrelated chatter or marketing copy?"
                ),
            },
            "needs_chapter_slicing": {
                "type": "noul",
                "instructions": (
                    "Is this a long multi-topic source (e.g. multi-chapter textbook or long multi-part lecture) "
                    "that should be split into separate chapters?"
                ),
            },
            "needs_llm_cleanup": {
                "type": "noul",
                "instructions": (
                    f"Does this source contain messy auto-captions, sponsor reads, heavy non-{lang_name} mixing, "
                    "or grammar explanations that require an LLM to rewrite into structured concepts & drills?"
                ),
            },
            "transform_recipe": {
                "type": "choice",
                "instructions": f"Which Samantha study workspace format fits this {lang_name} source best?",
                "criteria": {
                    "textbook_adaptive": (
                        "Textbook chapter or lesson explaining grammar/concepts with examples & exercises "
                        "-> build Concepts + Metaphors + Speak Lines + Oral Grammar Drills"
                    ),
                    "dialogue_shadow": (
                        "Natural conversation, podcast, interview, or YouTube vlog "
                        "-> extract clean speakable turns for shadowing & roleplay"
                    ),
                    "reading_passage": (
                        "News article, blog post, or story -> clean sentences for reading & Q&A"
                    ),
                    "vocab_drill": (
                        "Vocabulary list, phrasebook, or top-N expressions -> flashcards & example lines"
                    ),
                },
            },
            "cefr_level": {
                "type": "score",
                "instructions": f"Rate the CEFR difficulty of the actual {lang_name} content in this sample.",
                "criteria": list(CEFR_LEVELS),
            },
            "recommended_drill_mode": {
                "type": "choice",
                "instructions": "Which Samantha speaking drill mode fits this material best?",
                "criteria": {
                    "shadow_repeat": "Pronunciation & rhythm shadowing line by line",
                    "rapid_qa": "Fast comprehension Q&A about an article or story",
                    "grammar_transform": "Oral grammar transformations & verb/case drills",
                    "recall_retell": "Retelling a story, vlog, or article in your own words",
                    "exam_prep": "Structured opinion/argument defense (Goethe/telc style)",
                },
            },
        }
        answers, latency_ms = await self.decide(state=state, questions=questions)
        if not answers:
            return None

        recipe, recipe_conf = _parse_choice(answers, "transform_recipe", RECIPE_NAMES, "reading_passage")
        drill_modes = ("shadow_repeat", "rapid_qa", "grammar_transform", "recall_retell", "exam_prep")
        drill_mode, _ = _parse_choice(answers, "recommended_drill_mode", drill_modes, "shadow_repeat")
        cefr_score = _parse_score_01(answers, "cefr_level", len(CEFR_LEVELS), default=0.4)
        # If Jev returned an exact CEFR string directly in choice/value, honor it
        raw_cefr = answers.get("cefr_level")
        if isinstance(raw_cefr, dict) and str(raw_cefr.get("choice") or "").upper() in CEFR_LEVELS:
            cefr_level = str(raw_cefr["choice"]).upper()
        elif isinstance(raw_cefr, str) and raw_cefr.upper() in CEFR_LEVELS:
            cefr_level = raw_cefr.upper()
        else:
            cefr_level = _score_to_cefr(cefr_score)

        return JevTriageDecision(
            has_target_content=_parse_noul(answers, "has_target_content", 0.8),
            needs_chapter_slicing=_parse_noul(answers, "needs_chapter_slicing", 0.1),
            needs_llm_cleanup=_parse_noul(answers, "needs_llm_cleanup", 0.8),
            transform_recipe=recipe,
            recipe_confidence=recipe_conf,
            cefr_level=cefr_level,
            recommended_drill_mode=drill_mode,
            latency_ms=latency_ms,
            provider=self.provider,
        )

    async def score_segment(
        self,
        index: int,
        segment_text: str,
        *,
        target_lang: str,
        learner_cefr: str,
        weak_spots: list[str],
        due_vocab: list[str],
    ) -> JevSegmentScore:
        lang_name = _LANG_DISPLAY.get(target_lang.lower(), target_lang.upper())
        state = {
            "target_language": lang_name,
            "learner_cefr": learner_cefr,
            "learner_weak_spots": weak_spots[:8],
            "due_vocab": due_vocab[:8],
            "segment": segment_text[:1400],
        }
        questions = {
            "is_junk_or_sponsor": {
                "type": "noul",
                "instructions": (
                    "Is this segment mainly boilerplate noise: a YouTube intro/outro, subscribe plug, "
                    "sponsor ad, copyright page, table of contents, page header, or answer key?"
                ),
            },
            "is_speakable": {
                "type": "noul",
                "instructions": (
                    f"Does this segment contain useful {lang_name} sentences, dialogue, or teaching examples "
                    "a learner can practice aloud?"
                ),
            },
            "pedagogical_value": {
                "type": "score",
                "instructions": f"How valuable is this segment for learning practical spoken {lang_name}?",
                "criteria": ["filler", "low", "moderate", "high", "essential"],
            },
            "learner_fit": {
                "type": "score",
                "instructions": (
                    f"How well does this segment match a {learner_cefr} learner (i+1 sweet spot) "
                    "and reinforce their weak spots or due vocabulary?"
                ),
                "criteria": ["poor fit", "okay", "good fit", "ideal match"],
            },
        }
        answers, _ = await self.decide(state=state, questions=questions)
        if not answers:
            return JevSegmentScore(
                index=index,
                text=segment_text,
                is_junk_or_sponsor=0.0,
                is_speakable=0.8,
                pedagogical_value=0.6,
                learner_fit=0.6,
                combined_score=0.6,
                keep=True,
            )

        junk = _parse_noul(answers, "is_junk_or_sponsor", 0.1)
        speakable = _parse_noul(answers, "is_speakable", 0.8)
        ped = _parse_score_01(answers, "pedagogical_value", 5, 0.6)
        fit = _parse_score_01(answers, "learner_fit", 4, 0.6)
        combined = round(0.55 * ped + 0.45 * fit, 4)
        keep = junk < 0.62 and speakable >= 0.38
        return JevSegmentScore(
            index=index,
            text=segment_text,
            is_junk_or_sponsor=junk,
            is_speakable=speakable,
            pedagogical_value=ped,
            learner_fit=fit,
            combined_score=combined,
            keep=keep,
        )

    async def evaluate_and_select(
        self,
        raw_text: str,
        *,
        source_kind: str,
        target_lang: str,
        learner_cefr: str = "B1",
        weak_spots: list[str] | None = None,
        due_vocab: list[str] | None = None,
        max_selected_segments: int = 14,
    ) -> JevSelectionResult | None:
        """Run full Stage-1 Jev Triage + parallel Segment Selection."""
        if not self.available or not raw_text.strip():
            return None

        weak = weak_spots or []
        due = due_vocab or []
        triage = await self.triage_material(
            raw_text,
            source_kind=source_kind,
            target_lang=target_lang,
            learner_cefr=learner_cefr,
            weak_spots=weak,
            due_vocab=due,
        )
        if triage is None:
            return None

        lang_name = _LANG_DISPLAY.get(target_lang.lower(), target_lang.upper())
        # 1. Instant calibrated early rejection (~150ms) when clearly wrong language / no target content
        if triage.has_target_content < 0.30:
            return JevSelectionResult(
                triage=triage,
                selected_text="",
                kept_segments=0,
                dropped_segments=1,
                total_segments=1,
                fast_path_skip_llm=False,
                rejected=True,
                rejection_reason=(
                    f"Jev Decision Gate ({int(triage.has_target_content * 100)}% {lang_name} confidence): "
                    f"this source doesn't appear to contain authentic {lang_name} lessons or sentences. "
                    f"Share a {lang_name} source or switch your Target language in the top-left menu."
                ),
                note=f"Jev ({triage.provider} · {triage.latency_ms}ms): rejected non-{lang_name} source.",
            )

        # 2. Segment-level parallel selection on multi-segment texts (books, YouTube transcripts, long articles)
        candidates = split_into_candidate_segments(raw_text, target_chars=900, max_segments=24)
        total_segs = len(candidates)
        selected_text = raw_text
        kept_count = total_segs
        dropped_count = 0

        if total_segs >= 4:
            sem = asyncio.Semaphore(6)

            async def _bounded(idx: int, seg: str) -> JevSegmentScore:
                async with sem:
                    return await self.score_segment(
                        idx,
                        seg,
                        target_lang=target_lang,
                        learner_cefr=learner_cefr,
                        weak_spots=weak,
                        due_vocab=due,
                    )

            scores = await asyncio.gather(*(_bounded(i, seg) for i, seg in enumerate(candidates)))
            is_textbook = triage.transform_recipe == "textbook_adaptive"
            if is_textbook:
                # Grammar lessons / textbook chapters mix base-language explanations with target examples;
                # only drop genuine junk/sponsors so we never discard key grammar sub-topics!
                passing = [s for s in scores if s.is_junk_or_sponsor < 0.65]
                keep_cap = max(max_selected_segments, 18)
            else:
                passing = [s for s in scores if s.keep]
                keep_cap = max_selected_segments
            if not passing:
                # Never drop everything if triage passed — fall back to top 4 segments
                passing = sorted(scores, key=lambda s: s.combined_score, reverse=True)[:4]
            # Rank by pedagogical_value + learner_fit, then restore chronological order
            top_ranked = sorted(passing, key=lambda s: s.combined_score, reverse=True)[:keep_cap]
            top_ordered = sorted(top_ranked, key=lambda s: s.index)
            selected_text = "\n\n".join(s.text for s in top_ordered)
            kept_count = len(top_ordered)
            dropped_count = total_segs - kept_count

        # 3. Fast-path: clean pure reading/dialogue with low cleanup probability skips Gemini Flash
        fast_path = (
            triage.needs_llm_cleanup < 0.25
            and triage.transform_recipe in ("reading_passage", "dialogue_shadow")
            and triage.has_target_content >= 0.80
        )

        seg_summary = (
            f" · selected {kept_count}/{total_segs} segments (dropped {dropped_count} noise)"
            if total_segs >= 4
            else ""
        )
        route_tag = " · fast-path (<1s)" if fast_path else ""
        note = (
            f"Jev System-1 ({triage.provider} · {triage.latency_ms}ms): "
            f"{triage.transform_recipe} · CEFR {triage.cefr_level}{seg_summary}{route_tag}"
        )
        return JevSelectionResult(
            triage=triage,
            selected_text=selected_text,
            kept_segments=kept_count,
            dropped_segments=dropped_count,
            total_segments=total_segs,
            fast_path_skip_llm=fast_path,
            note=note,
        )
