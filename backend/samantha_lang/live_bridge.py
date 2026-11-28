"""Bidirectional WebSocket bridge between the browser and Gemini Live API (+ Demo Mode)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from .config import Settings
from .materials import _LANG_STOPWORDS, _score_latin_languages
from .models import LANGUAGES
from .prompts import LIVE_TOOL_DECLARATIONS, build_system_instruction
from .store import LanguageStore

log = logging.getLogger("samantha.live")

DEMO_SCRIPT: dict[str, dict[str, Any]] = {
    "es": {
        "greeting": "¡Hola! Qué gusto hablar contigo. ¿Qué te gustaría pedir hoy o de qué quieres charlar?",
        "phrase": {
            "phrase": "Me gustaría tomar un cortado, por favor.",
            "reading": "meh goos-tah-REE-ah toh-MAR oon kor-TAH-doh",
            "translation": "I would like to have a cortado, please.",
            "literal": "To me it would please to take a cortado, please.",
            "note": "Using 'me gustaría' sounds much warmer and more polite than 'quiero' at a café.",
        },
        "correction": {
            "spoken": "Yo quiero un café con leche",
            "natural": "Me pones un café con leche, por favor",
            "explanation": "In Spain, 'me pones...' is the everyday natural way to order at the counter.",
            "category": "phrasing",
        },
        "vocab": {
            "term": "ponerse al día",
            "reading": "poh-NEHR-seh ahl DEE-ah",
            "translation": "to catch up (with someone)",
            "example": "Qué bien vernos para ponernos al día.",
            "tags": ["idiom", "conversation"],
        },
    },
    "de": {
        "greeting": "Hallo! Schön, dass du da bist. Worüber möchtest du heute sprechen?",
        "phrase": {
            "phrase": "Ich hätte gern einen Hafercappuccino zum Mitnehmen.",
            "reading": "ikh HET-teh gehrn EYE-nen HAH-fer-kap-oo-CHEE-noh",
            "translation": "I'd like an oat cappuccino to go.",
            "literal": "I would have gladly an oat-cappuccino to take-with.",
            "note": "'Ich hätte gern...' is the polite gold standard for ordering anywhere in Germany.",
        },
        "correction": {
            "spoken": "Ich bin sehr kalt heute",
            "natural": "Mir ist heute richtig kalt",
            "explanation": "Use dative 'Mir ist kalt' — 'Ich bin kalt' means you are emotionally cold!",
            "category": "grammar",
        },
        "vocab": {
            "term": "Feierabend",
            "reading": "FY-er-ah-bent",
            "translation": "the peaceful end of the workday",
            "example": "Endlich Feierabend — gehen wir spazieren?",
            "tags": ["culture", "daily"],
        },
    },
    "ja": {
        "greeting": "こんにちは！今日はどんなことを話しましょうか？ゆっくりで大丈夫ですよ。",
        "phrase": {
            "phrase": "ホットのカフェラテを一つお願いします。",
            "reading": "Hotto no kafe-rate o hitotsu onegaishimasu.",
            "translation": "One hot café latte, please.",
            "literal": "Hot's café-latte [obj] one-thing please.",
            "note": "Adding 一つ (hitotsu) before お願いします sounds effortlessly natural in cafés.",
        },
        "correction": {
            "spoken": "昨日、友達に会うです",
            "natural": "昨日、友達に会いました",
            "explanation": "Past tense of 会う (to meet) in polite form is 会いました (aimashita).",
            "category": "grammar",
        },
        "vocab": {
            "term": "なるほど",
            "reading": "naruhodo",
            "translation": "I see / that makes sense",
            "example": "なるほど、そういう意味だったんですね。",
            "tags": ["conversation", "reaction"],
        },
    },
    "fr": {
        "greeting": "Salut ! Ça me fait plaisir de t'entendre. Comment s'est passée ta journée ?",
        "phrase": {
            "phrase": "Je vais prendre un noisette et un croissant, s'il vous plaît.",
            "reading": "zhuh veh PRAHN-druh uhn nwah-ZET",
            "translation": "I'll have an espresso with a dash of milk and a croissant, please.",
            "literal": "I am going to take a hazelnut-colored coffee...",
            "note": "In France, 'Je vais prendre...' is the most natural way to order.",
        },
        "correction": {
            "spoken": "Je suis excitée de te voir",
            "natural": "J'ai trop hâte de te voir",
            "explanation": "Use 'avoir hâte de' for looking forward to something — 'excité(e)' has a different nuance.",
            "category": "vocabulary",
        },
        "vocab": {
            "term": "ça marche",
            "reading": "sah marsh",
            "translation": "sounds good / works for me",
            "example": "On se retrouve à dix-huit heures ? — Oui, ça marche !",
            "tags": ["idiom", "everyday"],
        },
    },
}


def _demo_pack(lang_code: str) -> dict[str, Any]:
    if lang_code in DEMO_SCRIPT:
        return DEMO_SCRIPT[lang_code]
    lang = next((x for x in LANGUAGES if x["code"] == lang_code), LANGUAGES[0])
    return {
        "greeting": lang["greeting"],
        "phrase": {
            "phrase": lang["greeting"],
            "reading": "",
            "translation": "Hello! How is your day going?",
            "literal": "",
            "note": f"A warm, everyday opening in {lang['name']}.",
        },
        "correction": {
            "spoken": "I go yesterday to market",
            "natural": "I went to the market yesterday",
            "explanation": "Use simple past tense for completed actions yesterday.",
            "category": "grammar",
        },
        "vocab": {
            "term": lang["native"] or lang["name"],
            "reading": "",
            "translation": f"{lang['name']} (target language)",
            "example": lang["greeting"],
            "tags": ["starter"],
        },
    }


def _execute_tool(
    name: str,
    args: dict[str, Any],
    *,
    store: LanguageStore,
    language: str,
    material: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Execute a Gemini Live tool call against SQLite and return (tool_result, ui_surface_event)."""
    if name == "show_drill_prompt":
        focus = args.get("focus_words")
        sents = (material.get("sentences") if material else None) or []
        raw_step = args.get("step", 1)
        try:
            step = max(1, int(raw_step))
        except (TypeError, ValueError):
            step = 1
        raw_total = args.get("total_steps", len(sents) or 6)
        try:
            total_steps = max(1, int(raw_total))
        except (TypeError, ValueError):
            total_steps = len(sents) or 6
        german_cue = str(args.get("german_cue", "")).strip()
        if not german_cue and sents:
            german_cue = sents[(step - 1) % len(sents)]
        sent_phrases = (material.get("sentence_phrases") if material else None) or []
        chunks = sent_phrases[(step - 1) % len(sent_phrases)] if sent_phrases else [german_cue]
        raw_pidx = args.get("phrase_index")
        try:
            phrase_index = int(raw_pidx) if raw_pidx is not None else (1 if len(chunks) > 1 else 0)
        except (TypeError, ValueError):
            phrase_index = 1 if len(chunks) > 1 else 0
        raw_ptot = args.get("total_phrases")
        try:
            total_phrases = max(1, int(raw_ptot)) if raw_ptot is not None else len(chunks)
        except (TypeError, ValueError):
            total_phrases = len(chunks)
        active_phrase = str(args.get("active_phrase", "")).strip()
        if not active_phrase and phrase_index > 0 and chunks:
            active_phrase = chunks[(phrase_index - 1) % len(chunks)]
        card = {
            "drill_title": str(args.get("drill_title", "Speaking Drill")).strip(),
            "step": step,
            "total_steps": total_steps,
            "phrase_index": phrase_index,
            "total_phrases": total_phrases,
            "active_phrase": active_phrase,
            "german_cue": german_cue,
            "english_translation": str(
                args.get("english_translation") or args.get("translation") or ""
            ).strip(),
            "instruction": str(args.get("instruction", "")).strip(),
            "focus_words": [str(w) for w in focus] if isinstance(focus, list) else [],
            "grammar_focus": str(args.get("grammar_focus", "")).strip(),
        }
        return {"ok": True, "shown": True}, {"type": "surface", "kind": "drill_prompt", "data": card}

    if name == "show_pronunciation_drill":
        raw_attempt = args.get("attempt", 1)
        raw_max = args.get("max_attempts", 2)
        try:
            attempt = max(1, int(raw_attempt))
        except (TypeError, ValueError):
            attempt = 1
        try:
            max_attempts = max(1, int(raw_max))
        except (TypeError, ValueError):
            max_attempts = 2
        card = {
            "word": str(args.get("word", "")).strip(),
            "syllables": str(args.get("syllables", "")).strip(),
            "tip": str(args.get("tip", "")).strip(),
            "meaning": str(args.get("meaning", "")).strip(),
            "attempt": attempt,
            "max_attempts": max_attempts,
        }
        return {"ok": True, "shown": True}, {"type": "surface", "kind": "pronunciation_drill", "data": card}

    if name == "show_phrase_card":
        card = {
            "phrase": str(args.get("phrase", "")).strip(),
            "reading": str(args.get("reading", "")).strip(),
            "translation": str(args.get("translation", "")).strip(),
            "literal": str(args.get("literal", "")).strip(),
            "note": str(args.get("note", "")).strip(),
        }
        return {"ok": True, "shown": True}, {"type": "surface", "kind": "phrase_card", "data": card}

    if name == "log_correction":
        item = store.add_correction(
            language=language,
            spoken=str(args.get("spoken", "")).strip() or "(spoken)",
            natural=str(args.get("natural", "")).strip() or "(natural)",
            explanation=str(args.get("explanation", "")).strip(),
            category=str(args.get("category", "phrasing")).strip() or "phrasing",
        )
        return {"ok": True, "id": item["id"]}, {"type": "surface", "kind": "correction", "data": item}

    if name == "save_vocabulary":
        tags = args.get("tags")
        tag_list = [str(t) for t in tags] if isinstance(tags, list) else []
        item = store.add_vocab(
            language=language,
            term=str(args.get("term", "")).strip() or "(term)",
            reading=str(args.get("reading", "")).strip(),
            translation=str(args.get("translation", "")).strip() or "(translation)",
            example=str(args.get("example", "")).strip(),
            tags=tag_list,
        )
        return {"ok": True, "id": item["id"]}, {"type": "surface", "kind": "vocab_saved", "data": item}

    if name == "remember_fact":
        item = store.add_memory(
            fact=str(args.get("fact", "")).strip() or "Learner preference noted",
            category=str(args.get("category", "preference")).strip() or "preference",
        )
        return {"ok": True, "id": item["id"]}, {"type": "surface", "kind": "memory_saved", "data": item}

    if name == "dismiss_surface":
        return {"ok": True}, {"type": "surface", "kind": "dismiss"}

    return {"ok": False, "error": f"Unknown tool: {name}"}, None


def _clean_caption(text: str) -> str:
    """Strip stray markdown markers Gemini sometimes emits in audio transcripts."""
    cleaned = re.sub(r"[*_`]+", "", text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _dedupe_repeated_caption(text: str) -> str:
    """Collapse back-to-back duplicated utterance replays (e.g. 'Wunderbar!...gestalten."Wunderbar!...')."""
    s = _clean_caption(text)
    if len(s) < 24:
        return s
    # Check if the opening prefix (>= 18 chars) repeats later in the same turn
    prefix = s[:20]
    second_idx = s.find(prefix, 20)
    if second_idx != -1:
        # Keep the cleaner/longer copy (usually the second replay if it's still streaming, else first)
        first = s[:second_idx].strip()
        second = s[second_idx:].strip()
        return second if len(second) >= len(first) else first
    return s


def _append_transcript_chunk(buf: list[str], chunk: str) -> str:
    """Safely append incremental or cumulative transcription chunks without duplication."""
    if not chunk:
        return _dedupe_repeated_caption("".join(buf))
    current = "".join(buf)
    # If Gemini sends a cumulative snapshot instead of a delta, replace buffer
    if current and chunk.startswith(current):
        buf[:] = [chunk]
    else:
        # Insert a space if a new sentence glues onto terminal punctuation without whitespace
        if current and current[-1] in '.!?"»“' and chunk[0].isalnum():
            buf.append(" ")
        buf.append(chunk)
    return _dedupe_repeated_caption("".join(buf))


def _is_meaningful_transcript(text: str) -> bool:
    return bool(re.search(r"[A-Za-z0-9ÄÖÜäöüß\u3040-\u9fff]", text))


_FOREIGN_NON_LATIN_RX = re.compile(
    r"[\u0370-\u03FF\u0400-\u04FF\u0590-\u05FF\u0600-\u06FF\u0900-\u0DFF\u0E00-\u0E7F]"
)
_CJK_KANA_RX = re.compile(r"[\u3040-\u30FF\u4E00-\u9FFF]")
_HANGUL_RX = re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF]")
_TURKISH_UNIQUE_RX = re.compile(r"[ğĞıİşŞ]")
_PORTUGUESE_UNIQUE_RX = re.compile(r"[ãÃõÕ]")
_SPANISH_UNIQUE_RX = re.compile(r"[¿¡ñÑ]")
_SLAVIC_VIET_UNIQUE_RX = re.compile(r"[łŁńŃśŚźŹżŻąĄćĆęĘřŘěĚůŮčČăĂîÎșȘțȚơƠưƯđĐ]")
_KNOWN_ASR_HALLUCINATION_PHRASES = (
    "allah versin",
    "abone ol",
    "teşekkür ederim",
    "subtítulos",
    "sous-titres",
    "amara.org",
)


def _is_plausible_user_caption(text: str, target_lang: str = "de", native_lang: str = "en") -> bool:
    """Filter out obvious multilingual ASR hallucinations (e.g. Portuguese/Turkish/Arabic noise during EN→DE)."""
    if not _is_meaningful_transcript(text):
        return False
    allowed = {(target_lang or "de").lower(), (native_lang or "en").lower()}

    # 1. Reject foreign scripts unrelated to the learner's active (Base, Target) pair
    if _FOREIGN_NON_LATIN_RX.search(text):
        return False
    if _CJK_KANA_RX.search(text) and not (allowed & {"ja", "zh"}):
        return False
    if _HANGUL_RX.search(text) and "ko" not in allowed:
        return False

    # 2. Reject unique diacritics from languages outside the active pair
    if _TURKISH_UNIQUE_RX.search(text):
        return False
    if _PORTUGUESE_UNIQUE_RX.search(text) and "pt" not in allowed:
        return False
    if _SPANISH_UNIQUE_RX.search(text) and "es" not in allowed:
        return False
    if _SLAVIC_VIET_UNIQUE_RX.search(text):
        return False

    low = text.lower()
    if any(phrase in low for phrase in _KNOWN_ASR_HALLUCINATION_PHRASES):
        return False

    # 3. Multi-word wrong-Latin-language check (e.g. Portuguese/Spanish/French hallucination during EN→DE)
    words = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿßœæŒÆ]+", text)
    if len(words) >= 3 and any(lang in _LANG_STOPWORDS for lang in allowed):
        scores = _score_latin_languages(text)
        allowed_score = max((scores.get(lang, 0.0) for lang in allowed), default=0.0)
        foreign_scores = [v for k, v in scores.items() if k not in allowed]
        best_foreign = max(foreign_scores, default=0.0)
        if best_foreign >= 2.0 and best_foreign > allowed_score * 1.5:
            return False

    return True


async def _send_json(ws: WebSocket, payload: dict[str, Any]) -> None:
    await ws.send_text(json.dumps(payload))


def _make_demo_drill_card(
    *,
    drill_mode: str,
    cefr: str,
    material: dict[str, Any] | None,
    step_idx: int,
) -> tuple[dict[str, Any], str]:
    """Build a realistic German speaking drill card + spoken line directly from the active material."""
    sentences = (material.get("sentences") if material else None) or [
        "Ich hätte gern einen großen Kaffee mit Hafermilch zum Mitnehmen.",
        "Viele Menschen sparen durch Homeoffice jeden Tag wertvolle Pendelzeit.",
        "Allerdings verschwimmen zu Hause oft die Grenzen zwischen Arbeit und Freizeit.",
    ]
    terms = (material.get("key_terms") if material else None) or ["Feierabend", "Pendelzeit", "Alltag"]
    total = min(len(sentences), 8)
    idx = step_idx % max(1, total)
    cue = sentences[idx]
    focus_slice = terms[idx : idx + 3] or terms[:3]

    if drill_mode == "shadow_repeat":
        card = {
            "drill_title": f"Nachsprechen · {cefr}",
            "step": idx + 1,
            "total_steps": total,
            "german_cue": cue,
            "english_translation": "",
            "instruction": "Sprich diesen Satz laut nach — achte auf Rhythmus, Umlaute und Satzmelodie.",
            "focus_words": focus_slice,
            "grammar_focus": "Aussprache & Intonation",
        }
        return card, f"Hör kurz zu und sprich mir nach: {cue}"

    if drill_mode == "grammar_transform":
        targets = {
            "A1": ("Präsens → Frage mit Sie", "Formuliere den Satz als höfliche Frage mit ‚Sie‘."),
            "A2": ("Präsens → Perfekt", "Sag diesen Satz laut im Perfekt (mit haben/sein)."),
            "B1": ("Nebensatz mit ‚weil‘ oder ‚obwohl‘", "Verbinde diese Idee laut mit ‚weil‘ oder ‚obwohl‘ (Verb am Ende!)."),
            "B2": ("Konjunktiv II / Passiv", "Formuliere den Gedanken im Konjunktiv II oder im Passiv."),
            "C1": ("Nominalisierung ↔ Verbalstil", "Formuliere den Satz gehoben im Verbal- oder Nominalstil um."),
            "C2": ("Indirekte Rede (Konjunktiv I)", "Gib diese Aussage flüssig in indirekter Rede wieder."),
        }
        g_focus, instr = targets.get(cefr, targets["B1"])
        card = {
            "drill_title": f"Umformung · {cefr}",
            "step": idx + 1,
            "total_steps": total,
            "german_cue": cue,
            "instruction": instr,
            "focus_words": focus_slice,
            "grammar_focus": g_focus,
        }
        return card, f"Umformungsübung Schritt {idx + 1}: {instr}"

    if drill_mode == "rapid_qa":
        card = {
            "drill_title": f"Fragen & Antworten · {cefr}",
            "step": idx + 1,
            "total_steps": total,
            "german_cue": f"Was denkst du darüber: „{cue}“?",
            "instruction": "Antworte spontan in 2–3 Sätzen auf Deutsch und bau mindestens ein Schlüsselwort ein.",
            "focus_words": focus_slice,
            "grammar_focus": f"Spontanes Sprechen ({cefr})",
        }
        return card, f"Kurze Frage zum Text: Wie siehst du das — {cue}"

    if drill_mode == "recall_retell":
        card = {
            "drill_title": f"Nacherzählen · {cefr}",
            "step": idx + 1,
            "total_steps": total,
            "german_cue": material["title"] if material else "Dein Text",
            "instruction": "Fasse diesen Abschnitt in deinen eigenen Worten zusammen — nutze die Schlüsselbegriffe unten.",
            "focus_words": terms[:5],
            "grammar_focus": "Redefluss & Kohärenz",
        }
        return card, "Erzähl mir den Kern des Textes frei in deinen eigenen Worten nach — ganz ohne Druck."

    if drill_mode == "exam_prep":
        card = {
            "drill_title": f"Goethe / telc Sprechen · {cefr}",
            "step": idx + 1,
            "total_steps": 3,
            "german_cue": f"Stellungnahme zu: {material['title'] if material else cue}",
            "instruction": "Strukturiere kurz: Einleitung → Pro & Contra → deine eigene Meinung → Fazit.",
            "focus_words": ["einerseits … andererseits", "meiner Ansicht nach", "zusammenfassend"],
            "grammar_focus": f"Prüfungstraining {cefr}",
        }
        return card, f"Prüfungssimulation {cefr}: Nimm kurz Stellung zum Thema ‚{material['title'] if material else 'Alltag'}‘. Ich höre dir zu."

    return {
        "drill_title": f"Freies Gespräch · {cefr}",
        "step": idx + 1,
        "total_steps": total,
        "german_cue": cue,
        "instruction": "Sprich frei weiter — wir flechten den Text ganz natürlich ein.",
        "focus_words": focus_slice,
        "grammar_focus": "",
    }, f"Lass uns locker darüber reden: {cue}"


async def _run_demo_session(
    ws: WebSocket,
    *,
    store: LanguageStore,
    profile: dict[str, Any],
    scenario: dict[str, Any],
    material: dict[str, Any] | None,
    drill_mode: str,
) -> None:
    """Interactive Demo Mode so the full UX, 3D presence, material drills, cards, and SRS work without an API key."""
    lang_code = profile["target_language"]
    cefr = profile.get("cefr_level", "B1")
    pack = _demo_pack(lang_code)
    transcript: list[dict[str, str]] = []
    started = time.time()
    drill_step = 0

    await _send_json(
        ws,
        {
            "type": "session_ready",
            "mode": "demo",
            "model": "demo-local",
            "scenario": scenario,
            "language": lang_code,
            "drill_mode": drill_mode,
            "material_title": material["title"] if material else "",
        },
    )
    await _send_json(ws, {"type": "state", "phase": "speaking"})
    await asyncio.sleep(0.35)

    if drill_mode != "free_talk" or material is not None:
        card, opening = _make_demo_drill_card(
            drill_mode=drill_mode,
            cefr=cefr,
            material=material,
            step_idx=drill_step,
        )
        await _send_json(ws, {"type": "surface", "kind": "drill_prompt", "data": card})
        greeting = opening
    else:
        greeting = pack["greeting"]

    transcript.append({"role": "tutor", "text": greeting})
    await _send_json(ws, {"type": "transcript", "role": "tutor", "text": greeting, "final": True})
    await _send_json(ws, {"type": "state", "phase": "listening"})

    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                continue
            raw = msg.get("text")
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            mtype = data.get("type")
            if mtype == "end_session":
                break

            if mtype == "text":
                user_text = str(data.get("text", "")).strip()
                if not user_text:
                    continue
                transcript.append({"role": "user", "text": user_text})
                await _send_json(ws, {"type": "transcript", "role": "user", "text": user_text, "final": True})
                await _send_json(ws, {"type": "state", "phase": "thinking"})
                await asyncio.sleep(0.4)

                lower = user_text.lower()
                if "save" in lower or "vocab" in lower or "speicher" in lower:
                    term_from_mat = (material.get("key_terms") or [None])[0] if material else None
                    vocab_payload = (
                        {
                            "term": term_from_mat,
                            "reading": "",
                            "translation": f"Key term from '{material['title']}'",
                            "example": (material.get("sentences") or [""])[0],
                            "tags": [cefr, "material"],
                        }
                        if term_from_mat and material
                        else pack["vocab"]
                    )
                    _, event = _execute_tool("save_vocabulary", vocab_payload, store=store, language=lang_code)
                    if event:
                        await _send_json(ws, event)
                    reply = f"Gespeichert! ‚{vocab_payload['term']}‘ ist jetzt in deinem Wiederholungsdeck."
                elif "next" in lower or "weiter" in lower or "nächste" in lower:
                    drill_step += 1
                    card, spoken = _make_demo_drill_card(
                        drill_mode=drill_mode,
                        cefr=cefr,
                        material=material,
                        step_idx=drill_step,
                    )
                    await _send_json(ws, {"type": "surface", "kind": "drill_prompt", "data": card})
                    reply = spoken
                elif "translate" in lower or "explain" in lower or "hint" in lower or "erklär" in lower:
                    _, event = _execute_tool("show_phrase_card", pack["phrase"], store=store, language=lang_code)
                    if event:
                        await _send_json(ws, event)
                    reply = f"Hier ist eine kleine Hilfe dazu: {pack['phrase']['phrase']}"
                elif "pronunc" in lower or "aussprache" in lower or "retry" in lower:
                    word = ((material.get("key_terms") if material else None) or ["verschwimmen"])[0]
                    _, event = _execute_tool(
                        "show_pronunciation_drill",
                        {
                            "word": word,
                            "syllables": word.upper(),
                            "tip": "Sprich das Wort langsam und deutlich mit klarer Betonung.",
                            "meaning": "Target word retry",
                            "attempt": 1,
                            "max_attempts": 2,
                        },
                        store=store,
                        language=lang_code,
                        material=material,
                    )
                    if event:
                        await _send_json(ws, event)
                    reply = f"Kurz halt — sag dieses eine Wort noch einmal nach mir: {word}."
                elif "correct" in lower or "grammar" in lower or "mistake" in lower or "prüf" in lower:
                    _, event = _execute_tool("log_correction", pack["correction"], store=store, language=lang_code)
                    if event:
                        await _send_json(ws, event)
                    reply = f"Noch natürlicher klingt es so: {pack['correction']['natural']}"
                elif "slower" in lower or "langsam" in lower:
                    store.patch_profile({"speaking_speed": "slow"})
                    sents = (material.get("sentences") if material else None) or [pack["phrase"]["phrase"]]
                    reply = f"Klar, ich spreche langsamer: {sents[drill_step % len(sents)]}"
                elif "repeat" in lower or "wiederhol" in lower:
                    sents = (material.get("sentences") if material else None) or [pack["phrase"]["phrase"]]
                    reply = sents[drill_step % len(sents)]
                else:
                    drill_step += 1
                    card, spoken = _make_demo_drill_card(
                        drill_mode=drill_mode,
                        cefr=cefr,
                        material=material,
                        step_idx=drill_step,
                    )
                    await _send_json(ws, {"type": "surface", "kind": "drill_prompt", "data": card})
                    reply = (
                        f"Stark gemacht! Weiter zu Schritt {card['step']}: {spoken} "
                        "(Demo Mode — add GEMINI_API_KEY in .env for live native German audio.)"
                    )

                await _send_json(ws, {"type": "state", "phase": "speaking"})
                transcript.append({"role": "tutor", "text": reply})
                await _send_json(ws, {"type": "transcript", "role": "tutor", "text": reply, "final": True})
                await asyncio.sleep(0.35)
                await _send_json(ws, {"type": "state", "phase": "listening"})
    except WebSocketDisconnect:
        pass
    finally:
        if len(transcript) >= 2:
            saved = store.save_session(
                language=lang_code,
                scenario_id=scenario["id"],
                scenario_title=f"{material['title']} · {drill_mode}" if material else scenario["title"],
                summary=f"Demo drill session ({len(transcript)} turns, {cefr}).",
                transcript=transcript,
                duration_s=int(time.time() - started),
            )
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await _send_json(ws, {"type": "session_saved", "session": saved})


async def _run_single_gemini_session(
    *,
    ws: WebSocket,
    client: genai.Client,
    model_id: str,
    config: types.LiveConnectConfig,
    scenario: dict[str, Any],
    material: dict[str, Any] | None,
    active_drill: str,
    lang_code: str,
    native_lang: str,
    cefr_level: str,
    store: LanguageStore,
    client_queue: asyncio.Queue[tuple[str, Any]],
    browser_closed: asyncio.Event,
    transcript: list[dict[str, str]],
    resume_handle: str | None,
    first_connect: bool,
    skip_opening: bool = False,
) -> tuple[str | None, bool, str | None]:
    """Run one Gemini Live connection; returns (new_resume_handle, needs_reconnect, error_msg)."""
    user_buf: list[str] = []
    tutor_buf: list[str] = []
    send_lock = asyncio.Lock()
    tool_in_flight = False
    is_paused = False
    session_stop = asyncio.Event()
    needs_reconnect = False
    last_error_msg: str | None = None
    next_handle = resume_handle
    current_phase = "connecting"

    async def set_phase(phase: str) -> None:
        nonlocal current_phase
        if phase != current_phase:
            current_phase = phase
            await _send_json(ws, {"type": "state", "phase": phase})

    try:
        async with client.aio.live.connect(model=model_id, config=config) as session:
            await _send_json(
                ws,
                {
                    "type": "session_ready",
                    "mode": "live",
                    "model": model_id,
                    "scenario": scenario,
                    "language": lang_code,
                    "drill_mode": active_drill,
                    "material_title": material["title"] if material else "",
                },
            )
            await set_phase("listening")

            if first_connect and not skip_opening:
                if material and active_drill == "teach_lesson":
                    opening_prompt = (
                        f"Greet the learner warmly by name if known and start teaching the active lesson "
                        f"'{material['title']}' in Guided Teaching mode (CEFR {cefr_level}). "
                        "Briefly welcome them to this chapter/lesson, teach the first key concept or opening idea "
                        "in simple, friendly words with a vivid metaphor, and check in (or invite them to repeat "
                        "one short example phrase aloud)."
                    )
                elif material and active_drill != "free_talk":
                    opening_prompt = (
                        f"Start sentence 1 of the '{active_drill}' speaking drill at CEFR {cefr_level} "
                        f"using the active study material '{material['title']}'. "
                        "Call `show_drill_prompt` silently FIRST for sentence 1, Part 1 (phrase_index=1 if sentence 1 has multiple phrases, else 0), "
                        "greet the learner warmly by name if known, and speak ONLY that first short phrase clearly aloud in the target language for them to repeat."
                    )
                else:
                    opening_prompt = (
                        f"Begin the '{scenario['title']}' session now with one short, warm, "
                        "natural opening line in the target language."
                    )
                async with send_lock:
                    await session.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part(text=opening_prompt)]),
                        turn_complete=True,
                    )
            elif not resume_handle and transcript:
                recent = "\n".join(f"{t['role']}: {t['text']}" for t in transcript[-6:])
                async with send_lock:
                    await session.send_client_content(
                        turns=types.Content(
                            role="user",
                            parts=[
                                types.Part(
                                    text=(
                                        "Continue our German session seamlessly from right here "
                                        "(do not restart from step 1):\n" + recent
                                    )
                                )
                            ],
                        ),
                        turn_complete=True,
                    )

            async def client_to_gemini() -> None:
                nonlocal is_paused
                try:
                    while not session_stop.is_set() and not browser_closed.is_set():
                        try:
                            kind, val = await asyncio.wait_for(client_queue.get(), timeout=0.5)
                        except TimeoutError:
                            continue
                        if kind == "disconnect":
                            session_stop.set()
                            return
                        if kind == "pause":
                            is_paused = bool(val)
                            if is_paused and not tool_in_flight:
                                async with send_lock:
                                    await session.send_realtime_input(audio_stream_end=True)
                            continue
                        if kind == "pcm":
                            # Gate mic PCM while paused or while a tool call is pending
                            if tool_in_flight or is_paused:
                                continue
                            async with send_lock:
                                if not tool_in_flight and not is_paused:
                                    await session.send_realtime_input(
                                        audio=types.Blob(data=val, mime_type="audio/pcm;rate=16000")
                                    )
                        elif kind == "activity_end":
                            if tool_in_flight:
                                continue
                            async with send_lock:
                                await session.send_realtime_input(audio_stream_end=True)
                        elif kind in ("text", "stage_cue"):
                            if kind == "text":
                                transcript.append({"role": "user", "text": val})
                                await _send_json(
                                    ws,
                                    {"type": "transcript", "role": "user", "text": val, "final": True},
                                )
                            async with send_lock:
                                # Prefer send_realtime_input(text=...) on Gemini 3.x live so audio+text never conflict
                                if "3." in model_id:
                                    await session.send_realtime_input(text=val)
                                else:
                                    await session.send_client_content(
                                        turns=types.Content(role="user", parts=[types.Part(text=val)]),
                                        turn_complete=True,
                                    )
                except Exception as exc:  # noqa: BLE001
                    log.warning("client_to_gemini ended: %s", exc)
                    session_stop.set()

            async def gemini_to_client() -> None:
                nonlocal next_handle, tool_in_flight, needs_reconnect, last_error_msg
                try:
                    while not session_stop.is_set() and not browser_closed.is_set():
                        async for response in session.receive():
                            if session_stop.is_set() or browser_closed.is_set():
                                break

                            if response.session_resumption_update:
                                upd = response.session_resumption_update
                                if getattr(upd, "new_handle", None):
                                    next_handle = upd.new_handle

                            if response.go_away:
                                log.info("Gemini Live go_away received; reconnecting seamlessly")
                                needs_reconnect = True
                                session_stop.set()
                                break

                            if response.tool_call and response.tool_call.function_calls:
                                tool_in_flight = True
                                # Clear pre-tool partial tutor captions so post-tool speech never glues onto them
                                tutor_buf.clear()
                                try:
                                    await set_phase("thinking")
                                    fn_responses: list[types.FunctionResponse] = []
                                    for call in response.tool_call.function_calls:
                                        args = dict(call.args) if call.args else {}
                                        result, ui_event = _execute_tool(
                                            call.name or "",
                                            args,
                                            store=store,
                                            language=lang_code,
                                            material=material,
                                        )
                                        if ui_event:
                                            await _send_json(ws, ui_event)
                                        fn_responses.append(
                                            types.FunctionResponse(
                                                id=call.id,
                                                name=call.name,
                                                response=result,
                                            )
                                        )
                                    async with send_lock:
                                        await session.send_tool_response(function_responses=fn_responses)
                                    await asyncio.sleep(0.08)
                                finally:
                                    tool_in_flight = False

                            sc = response.server_content
                            if not sc:
                                continue

                            if sc.interrupted:
                                tutor_buf.clear()
                                await _send_json(ws, {"type": "interrupted"})
                                await set_phase("listening")

                            if sc.input_transcription and sc.input_transcription.text:
                                cleaned_u = _append_transcript_chunk(user_buf, sc.input_transcription.text)
                                if _is_plausible_user_caption(cleaned_u, lang_code, native_lang):
                                    await _send_json(
                                        ws,
                                        {
                                            "type": "transcript",
                                            "role": "user",
                                            "text": cleaned_u,
                                            "final": False,
                                        },
                                    )

                            if sc.output_transcription and sc.output_transcription.text:
                                cleaned_t = _append_transcript_chunk(tutor_buf, sc.output_transcription.text)
                                if cleaned_t:
                                    await _send_json(
                                        ws,
                                        {
                                            "type": "transcript",
                                            "role": "tutor",
                                            "text": cleaned_t,
                                            "final": False,
                                        },
                                    )

                            if sc.model_turn and sc.model_turn.parts:
                                for part in sc.model_turn.parts:
                                    if part.inline_data and part.inline_data.data:
                                        await set_phase("speaking")
                                        await ws.send_bytes(part.inline_data.data)

                            if sc.turn_complete:
                                if user_buf:
                                    u_text = _dedupe_repeated_caption("".join(user_buf))
                                    if _is_plausible_user_caption(u_text, lang_code, native_lang):
                                        transcript.append({"role": "user", "text": u_text})
                                        await _send_json(
                                            ws,
                                            {
                                                "type": "transcript",
                                                "role": "user",
                                                "text": u_text,
                                                "final": True,
                                            },
                                        )
                                    user_buf.clear()
                                if tutor_buf:
                                    t_text = _dedupe_repeated_caption("".join(tutor_buf))
                                    if t_text:
                                        transcript.append({"role": "tutor", "text": t_text})
                                        await _send_json(
                                            ws,
                                            {
                                                "type": "transcript",
                                                "role": "tutor",
                                                "text": t_text,
                                                "final": True,
                                            },
                                        )
                                    tutor_buf.clear()
                                await set_phase("listening")
                except Exception as exc:  # noqa: BLE001
                    log.warning("gemini_to_client ended: %s", exc)
                    last_error_msg = str(exc)
                    err_low = last_error_msg.lower()
                    if not browser_closed.is_set() and (
                        "1011" in last_error_msg
                        or "1006" in last_error_msg
                        or "1007" in last_error_msg
                        or "1008" in last_error_msg
                        or "inactivity" in err_low
                        or "internal error" in err_low
                    ):
                        if "1007" in last_error_msg or "1008" in last_error_msg or "inactivity" in err_low:
                            next_handle = None
                        needs_reconnect = True
                    session_stop.set()

            t1 = asyncio.create_task(client_to_gemini())
            t2 = asyncio.create_task(gemini_to_client())
            await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
            session_stop.set()
            for task in (t1, t2):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
    except Exception as exc:
        log.exception("Gemini Live connect error")
        last_error_msg = str(exc)
        if not browser_closed.is_set() and (
            "1011" in last_error_msg or "internal error" in last_error_msg.lower()
        ):
            needs_reconnect = True
        else:
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await _send_json(
                    ws,
                    {
                        "type": "error",
                        "message": (
                            f"Could not connect to Gemini Live ({model_id}): {exc}. "
                            "Check GEMINI_API_KEY and model selection in Settings."
                        ),
                    },
                )

    return next_handle, needs_reconnect, last_error_msg


async def run_live_websocket(
    ws: WebSocket,
    *,
    settings: Settings,
    store: LanguageStore,
    requested_mode: str = "auto",
    scenario_id: str | None = None,
    material_id: str | None = None,
    drill_mode: str | None = None,
    skip_opening: bool = False,
) -> None:
    await ws.accept()
    profile = store.get_profile()
    sc_id = scenario_id or profile.get("active_scenario_id") or "free_talk"
    scenario = store.get_scenario(sc_id)
    lang_code = profile["target_language"]
    active_drill = drill_mode or profile.get("drill_mode") or "shadow_repeat"
    mat_id = material_id if material_id is not None else profile.get("active_material_id")
    material = store.get_material(mat_id)

    use_demo = requested_mode == "demo" or (requested_mode == "auto" and not settings.live_available)
    if use_demo:
        await _run_demo_session(
            ws,
            store=store,
            profile=profile,
            scenario=scenario,
            material=material,
            drill_mode=active_drill,
        )
        return

    if not settings.live_available:
        await _send_json(
            ws,
            {
                "type": "error",
                "message": "GEMINI_API_KEY is not configured in .env. Switch to Demo Mode or add your key.",
            },
        )
        await ws.close(code=4400)
        return

    due_vocab = store.list_vocab(language=lang_code, due_only=True)
    recent_corrections = store.list_corrections(language=lang_code, limit=5)
    memories = store.list_memories(limit=8)

    system_instruction = build_system_instruction(
        profile=profile,
        scenario=scenario,
        due_vocab=due_vocab,
        recent_corrections=recent_corrections,
        memories=memories,
        material=material,
        drill_mode=active_drill,
    )

    model_id = profile.get("live_model") or settings.live_model
    voice_name = profile.get("voice_name") or "Aoede"

    client = genai.Client(api_key=settings.gemini_api_key, http_options={"api_version": "v1beta"})
    transcript: list[dict[str, str]] = []
    started = time.time()

    client_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=120)
    browser_closed = asyncio.Event()
    paused_event = asyncio.Event()
    resumed_event = asyncio.Event()
    resumed_event.set()

    async def browser_reader() -> None:
        try:
            while not browser_closed.is_set():
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    browser_closed.set()
                    with contextlib.suppress(asyncio.QueueFull):
                        client_queue.put_nowait(("disconnect", None))
                    return
                pcm = msg.get("bytes")
                if pcm:
                    if client_queue.full():
                        with contextlib.suppress(asyncio.QueueEmpty):
                            client_queue.get_nowait()
                    with contextlib.suppress(asyncio.QueueFull):
                        client_queue.put_nowait(("pcm", pcm))
                    continue
                raw = msg.get("text")
                if not raw:
                    continue
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                mtype = payload.get("type")
                if mtype == "end_session":
                    browser_closed.set()
                    with contextlib.suppress(asyncio.QueueFull):
                        client_queue.put_nowait(("disconnect", None))
                    return
                if mtype == "activity_end":
                    await client_queue.put(("activity_end", None))
                elif mtype == "pause":
                    now_paused = bool(payload.get("paused", False))
                    if now_paused:
                        paused_event.set()
                        resumed_event.clear()
                    else:
                        paused_event.clear()
                        resumed_event.set()
                    await client_queue.put(("pause", now_paused))
                elif mtype == "text":
                    text = str(payload.get("text", "")).strip()
                    if text:
                        await client_queue.put(("text", text))
                elif mtype == "stage_cue":
                    text = str(payload.get("text", "")).strip()
                    if text:
                        await client_queue.put(("stage_cue", text))
        except WebSocketDisconnect:
            browser_closed.set()
            with contextlib.suppress(asyncio.QueueFull):
                client_queue.put_nowait(("disconnect", None))
        except Exception as exc:  # noqa: BLE001
            log.warning("browser_reader ended: %s", exc)
            browser_closed.set()
            with contextlib.suppress(asyncio.QueueFull):
                client_queue.put_nowait(("disconnect", None))

    reader_task = asyncio.create_task(browser_reader())
    resume_handle: str | None = None
    first_connect = True
    reconnect_attempts = 0
    max_reconnects = 4

    await _send_json(ws, {"type": "state", "phase": "connecting"})

    try:
        while not browser_closed.is_set():
            config = types.LiveConnectConfig(
                response_modalities=[types.Modality.AUDIO],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
                    )
                ),
                system_instruction=types.Content(parts=[types.Part(text=system_instruction)]),
                tools=[types.Tool(function_declarations=LIVE_TOOL_DECLARATIONS)],
                input_audio_transcription=types.AudioTranscriptionConfig(),
                output_audio_transcription=types.AudioTranscriptionConfig(),
                session_resumption=types.SessionResumptionConfig(handle=resume_handle),
            )

            resume_handle, needs_reconnect, last_error_msg = await _run_single_gemini_session(
                ws=ws,
                client=client,
                model_id=model_id,
                config=config,
                scenario=scenario,
                material=material,
                active_drill=active_drill,
                lang_code=lang_code,
                native_lang=profile.get("native_language", "en"),
                cefr_level=profile["cefr_level"],
                store=store,
                client_queue=client_queue,
                browser_closed=browser_closed,
                transcript=transcript,
                resume_handle=resume_handle,
                first_connect=first_connect,
                skip_opening=skip_opening,
            )
            first_connect = False

            if browser_closed.is_set():
                break

            # If Gemini closed due to inactivity while the user is Paused, wait quietly at zero API cost
            # until the user clicks Resume, then reconnect seamlessly without showing any error!
            if needs_reconnect and paused_event.is_set():
                log.info("Gemini idle timeout while paused; holding cleanly until Resume")
                wait_resume = asyncio.create_task(resumed_event.wait())
                wait_close = asyncio.create_task(browser_closed.wait())
                await asyncio.wait([wait_resume, wait_close], return_when=asyncio.FIRST_COMPLETED)
                for t in (wait_resume, wait_close):
                    t.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await t
                if browser_closed.is_set():
                    break
                reconnect_attempts = 0
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await _send_json(ws, {"type": "state", "phase": "connecting"})
                while not client_queue.empty():
                    with contextlib.suppress(asyncio.QueueEmpty):
                        k, _ = client_queue.get_nowait()
                        if k == "disconnect":
                            browser_closed.set()
                            break
                continue

            if needs_reconnect and reconnect_attempts < max_reconnects:
                reconnect_attempts += 1
                log.info("Auto-reconnecting Gemini Live (attempt %d/%d)", reconnect_attempts, max_reconnects)
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await _send_json(ws, {"type": "interrupted"})
                    await _send_json(ws, {"type": "state", "phase": "connecting"})
                while not client_queue.empty():
                    with contextlib.suppress(asyncio.QueueEmpty):
                        k, _ = client_queue.get_nowait()
                        if k == "disconnect":
                            browser_closed.set()
                            break
                await asyncio.sleep(0.45 * reconnect_attempts)
                continue

            if last_error_msg and not browser_closed.is_set():
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await _send_json(ws, {"type": "error", "message": f"Gemini Live disconnected: {last_error_msg}"})
            break
    finally:
        browser_closed.set()
        reader_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader_task
        if len(transcript) >= 2:
            summary = f"Live voice conversation ({len(transcript)} turns) in {scenario['title']}."
            saved = store.save_session(
                language=lang_code,
                scenario_id=scenario["id"],
                scenario_title=f"{material['title']} · {active_drill}" if material else scenario["title"],
                summary=summary,
                transcript=transcript,
                duration_s=int(time.time() - started),
            )
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await _send_json(ws, {"type": "session_saved", "session": saved})
