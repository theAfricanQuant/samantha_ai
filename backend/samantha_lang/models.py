"""Pydantic schemas and language/voice/scenario catalogs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

CefrLevel = Literal["A1", "A2", "B1", "B2", "C1", "C2"]
CorrectionStyle = Literal["gentle_recast", "ask_first", "direct_coach"]
CaptionMode = Literal["off", "target", "bilingual"]
SpeakingSpeed = Literal["slow", "normal", "native"]
ReviewRating = Literal["again", "hard", "good", "easy"]
InstructionMode = Literal["de_only", "bilingual_voice"]
StrictnessLevel = Literal["gentle", "balanced", "strict", "native"]
TeachingStyle = Literal["simple_metaphors", "balanced", "exam_precise"]
DrillMode = Literal[
    "teach_lesson",
    "shadow_repeat",
    "rapid_qa",
    "grammar_transform",
    "recall_retell",
    "exam_prep",
    "free_talk",
]


DRILL_MODES: list[dict[str, str]] = [
    {
        "id": "teach_lesson",
        "title": "Guided Lesson (Teach)",
        "german_title": "Unterricht & Erklären",
        "subtitle": "Samantha teaches the book or lesson naturally with simple metaphors and occasionally invites you to shadow a line",
        "levels": "A1–C2",
    },
    {
        "id": "shadow_repeat",
        "title": "Shadow & Repeat",
        "german_title": "Nachsprechen",
        "subtitle": "Echo sentences from your material aloud with real-time pronunciation & rhythm coaching",
        "levels": "A1–C2",
    },
    {
        "id": "rapid_qa",
        "title": "Rapid Q&A",
        "german_title": "Fragen & Antworten",
        "subtitle": "Fast spoken comprehension & opinion questions anchored in your material",
        "levels": "A1–C2",
    },
    {
        "id": "grammar_transform",
        "title": "Grammar Transform",
        "german_title": "Umformungsübung",
        "subtitle": "Oral drills turning material sentences into Perfekt, Nebensätze (weil/obwohl), Passiv, or Konjunktiv II",
        "levels": "A1–C1",
    },
    {
        "id": "recall_retell",
        "title": "Recall & Retell",
        "german_title": "Nacherzählen",
        "subtitle": "Summarize the material aloud in your own words while weaving in key German expressions",
        "levels": "A2–C2",
    },
    {
        "id": "exam_prep",
        "title": "Goethe / telc Exam",
        "german_title": "Prüfungstraining Sprechen",
        "subtitle": "Structured A1–C2 oral exam drill: Kurzvortrag, Stellungnahme, and Pro/Contra defense",
        "levels": "A1–C2",
    },
    {
        "id": "free_talk",
        "title": "Free Conversation",
        "german_title": "Freies Gespräch",
        "subtitle": "Natural unscripted dialogue woven with your material and due review words",
        "levels": "All levels",
    },
]


LANGUAGES: list[dict[str, str]] = [
    {"code": "de", "name": "German", "native": "Deutsch", "greeting": "Hallo! Schön, dass du da bist. Wie läuft dein Tag?"},
    {"code": "es", "name": "Spanish", "native": "Español", "greeting": "¡Hola! ¿Qué tal tu día?"},
    {"code": "fr", "name": "French", "native": "Français", "greeting": "Salut ! Comment se passe ta journée ?"},
    {"code": "ja", "name": "Japanese", "native": "日本語", "greeting": "こんにちは！今日はどうだった？"},
    {"code": "zh", "name": "Mandarin", "native": "中文", "greeting": "你好！你今天过得怎么样？"},
    {"code": "it", "name": "Italian", "native": "Italiano", "greeting": "Ciao! Come va la tua giornata?"},
    {"code": "ko", "name": "Korean", "native": "한국어", "greeting": "안녕하세요! 오늘 하루 어땠어요?"},
    {"code": "pt", "name": "Portuguese", "native": "Português", "greeting": "Oi! Como está sendo o seu dia?"},
    {"code": "da", "name": "Danish", "native": "Dansk", "greeting": "Hej! Hvordan har din dag været?"},
    {"code": "en", "name": "English", "native": "English", "greeting": "Hey! How is your day going?"},
]

VOICES: list[dict[str, str]] = [
    {"id": "Aoede", "label": "Aoede", "character": "Warm, curious, conversational"},
    {"id": "Kore", "label": "Kore", "character": "Clear, calm, articulate"},
    {"id": "Puck", "label": "Puck", "character": "Playful, bright, upbeat"},
    {"id": "Charon", "label": "Charon", "character": "Deep, grounded, unhurried"},
    {"id": "Fenrir", "label": "Fenrir", "character": "Expressive, energetic, bold"},
    {"id": "Zephyr", "label": "Zephyr", "character": "Soft, gentle, patient"},
]

LIVE_MODELS: list[dict[str, str]] = [
    {
        "id": "gemini-2.5-flash-native-audio-preview-12-2025",
        "label": "Gemini 2.5 Flash Native Audio",
        "note": "Broadly available native audio model",
    },
    {
        "id": "gemini-3.1-flash-live-preview",
        "label": "Gemini 3.1 Flash Live Preview",
        "note": "Fast native audio preview",
    },
    {
        "id": "gemini-3.8-live",
        "label": "Gemini 3.8 Live",
        "note": "Latest low-latency live model",
    },
]

BUILTIN_SCENARIOS: list[dict[str, str]] = [
    {
        "id": "free_talk",
        "title": "Free Conversation",
        "subtitle": "Unscripted daily chat woven with your review words",
        "role": "A warm, attentive friend and language partner",
        "setting": "A relaxed conversation over coffee — follow their curiosity naturally.",
        "goal": "Keep the learner speaking comfortably, weave in 1–2 due vocab words, and offer gentle recasts.",
        "level_hint": "All levels",
    },
    {
        "id": "buergeramt",
        "title": "Bürgeramt & Anmeldung",
        "subtitle": "Register your address, handle forms, and practice formal Sie",
        "role": "Direct, matter-of-fact but helpful municipal clerk at the Bürgeramt",
        "setting": "Sitting at desk 14 with passport and Wohnungsgeberbestätigung in hand.",
        "goal": "Practice formal 'Sie', bureaucratic vocabulary, dates, addresses, and polite clarification.",
        "level_hint": "A2–B2",
    },
    {
        "id": "cafe_order",
        "title": "Bäckerei & Café",
        "subtitle": "Order Brötchen, coffee, and chat casually at the counter",
        "role": "Friendly local barista and baker during a relaxed morning",
        "setting": "A warm neighborhood bakery & café with fresh Brötchen, Brezeln, and seasonal coffee.",
        "goal": "Practice 'Ich hätte gern...', accusative articles, numbers, and natural small talk.",
        "level_hint": "A1–B1",
    },
    {
        "id": "apartment_viewing",
        "title": "Apartment Viewing",
        "subtitle": "Ask about rent, utilities, neighborhood noise, and lease terms",
        "role": "Practical landlord showing a bright two-room flat",
        "setting": "Standing in the living room of a newly renovated apartment.",
        "goal": "Practice asking detailed questions, negotiating dates, and understanding housing terms.",
        "level_hint": "A2–B2",
    },
    {
        "id": "job_interview",
        "title": "First-Round Interview",
        "subtitle": "Walk through your background, strengths, and a tricky follow-up",
        "role": "Thoughtful hiring manager at a creative tech studio",
        "setting": "A relaxed 15-minute intro call focused on real stories rather than buzzwords.",
        "goal": "Practice past tense narratives, structuring answers concisely, and confident tone.",
        "level_hint": "B1–C1",
    },
    {
        "id": "train_mixup",
        "title": "Train Platform Mix-up",
        "subtitle": "Your connection was canceled — rebook and find the right platform",
        "role": "Helpful but busy station attendant at the info counter",
        "setting": "A lively central station with 12 minutes before the next departure.",
        "goal": "Practice urgent clarification, times, directions, and staying calm under pressure.",
        "level_hint": "A2–B2",
    },
    {
        "id": "doctor_visit",
        "title": "Clinic Check-in",
        "subtitle": "Describe symptoms clearly and understand dosage instructions",
        "role": "Calm, empathetic family doctor",
        "setting": "A quiet examination room for a routine visit about a lingering cold.",
        "goal": "Practice body vocabulary, duration expressions, and confirming instructions.",
        "level_hint": "A2–B1",
    },
    {
        "id": "friendly_debate",
        "title": "Late-Night Debate",
        "subtitle": "Defend a point of view with nuance, idioms, and pushback",
        "role": "Witty, curious friend who gently plays devil's advocate",
        "setting": "A lively evening conversation about cities, art, work, or technology.",
        "goal": "Practice opinion framing, connectors, hypotheticals, and idiomatic phrasing.",
        "level_hint": "B2–C2",
    },
]


class ProfileUpdate(BaseModel):
    learner_name: str | None = None
    target_language: str | None = None
    native_language: str | None = None
    cefr_level: CefrLevel | None = None
    correction_style: CorrectionStyle | None = None
    caption_mode: CaptionMode | None = None
    speaking_speed: SpeakingSpeed | None = None
    voice_name: str | None = None
    live_model: str | None = None
    active_scenario_id: str | None = None
    drill_mode: DrillMode | None = None
    active_material_id: str | None = None
    repeat_mispronounced: bool | None = None
    instruction_mode: InstructionMode | None = None
    strictness: StrictnessLevel | None = None
    chunked_drills: bool | None = None
    teaching_style: TeachingStyle | None = None


class MaterialTextCreate(BaseModel):
    title: str = Field(min_length=2, max_length=120)
    content: str = Field(min_length=10, max_length=80000)
    language: str | None = None
    cefr_level: CefrLevel | None = None
    filter_target_only: bool = True


class MaterialUrlCreate(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    title: str | None = Field(default=None, max_length=120)
    language: str | None = None
    cefr_level: CefrLevel | None = None
    filter_target_only: bool = True


class BookYoutubeCreate(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    title: str | None = Field(default=None, max_length=120)
    language: str | None = None


class ScenarioCreate(BaseModel):
    title: str = Field(min_length=2, max_length=80)
    subtitle: str = Field(default="", max_length=160)
    role: str = Field(min_length=2, max_length=200)
    setting: str = Field(min_length=2, max_length=300)
    goal: str = Field(default="", max_length=300)
    level_hint: str = Field(default="Custom", max_length=40)


class VocabCreate(BaseModel):
    language: str | None = None
    term: str = Field(min_length=1, max_length=160)
    reading: str = Field(default="", max_length=160)
    translation: str = Field(min_length=1, max_length=240)
    definition: str = Field(default="", max_length=400)
    lemma: str = Field(default="", max_length=160)
    part_of_speech: str = Field(default="", max_length=60)
    example: str = Field(default="", max_length=420)
    context_translation: str = Field(default="", max_length=420)
    tags: list[str] = Field(default_factory=list)


class VocabReview(BaseModel):
    rating: ReviewRating


class CorrectionCreate(BaseModel):
    language: str | None = None
    spoken: str = Field(min_length=1, max_length=300)
    natural: str = Field(min_length=1, max_length=300)
    explanation: str = Field(default="", max_length=400)
    category: str = Field(default="phrasing", max_length=60)


class MemoryCreate(BaseModel):
    fact: str = Field(min_length=2, max_length=300)
    category: str = Field(default="preference", max_length=60)


class TranslateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1200)
    target_language: str = Field(default="English", max_length=60)


class DictionaryLookupRequest(BaseModel):
    word: str = Field(min_length=1, max_length=120)
    context: str = Field(default="", max_length=1200)
    target_language: str = Field(default="German", max_length=60)
    base_language: str = Field(default="English", max_length=60)
