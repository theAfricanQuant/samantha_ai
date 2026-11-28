export type CefrLevel = "A1" | "A2" | "B1" | "B2" | "C1" | "C2";
export type CorrectionStyle = "gentle_recast" | "ask_first" | "direct_coach";
export type CaptionMode = "off" | "target" | "bilingual";
export type SpeakingSpeed = "slow" | "normal" | "native";
export type ReviewRating = "again" | "hard" | "good" | "easy";
export type InstructionMode = "de_only" | "bilingual_voice";
export type StrictnessLevel = "gentle" | "balanced" | "strict" | "native";
export type TeachingStyle = "simple_metaphors" | "balanced" | "exam_precise";
export type PresencePhase = "idle" | "connecting" | "listening" | "thinking" | "speaking";
export type WorkspaceStage = "teach" | "shadow" | "drills" | "flashcards";
export type DrillMode =
  | "teach_lesson"
  | "shadow_repeat"
  | "rapid_qa"
  | "grammar_transform"
  | "recall_retell"
  | "exam_prep"
  | "free_talk";

export interface DrillModeItem {
  id: DrillMode;
  title: string;
  german_title: string;
  subtitle: string;
  levels: string;
}

export interface MaterialConcept {
  title: string;
  rule_simple: string;
  metaphor?: string;
  examples?: string[];
}

export interface MaterialExercise {
  kind: string;
  prompt: string;
  hint?: string;
  sample_answer?: string;
  concept_ref?: string;
}

export interface MaterialItem {
  id: string;
  language: string;
  title: string;
  source_type: string;
  source_ref: string;
  cefr_level: CefrLevel;
  lesson_type?: "reading" | "textbook";
  content: string;
  sentences: string[];
  sentence_phrases?: string[][];
  concepts?: MaterialConcept[];
  exercises?: MaterialExercise[];
  key_terms: string[];
  word_count: number;
  is_starter: boolean;
  created_at: string;
  filter_note?: string;
}

export interface BookChapter {
  index: number;
  title: string;
  start_page: number;
  end_page: number;
  summary: string;
  material_id: string;
  video_id?: string;
  video_url?: string;
  duration_s?: number;
  is_compilation?: boolean;
}

export interface BookItem {
  id: string;
  language: string;
  title: string;
  filename: string;
  total_pages: number;
  chapters: BookChapter[];
  studied_count: number;
  created_at: string;
}

export type SmartIngestResult =
  | { kind: "book"; book: BookItem; note?: string }
  | { kind: "material"; material: MaterialItem; note?: string };

export interface LanguageItem {
  code: string;
  name: string;
  native: string;
  greeting: string;
}

export interface VoiceItem {
  id: string;
  label: string;
  character: string;
}

export interface LiveModelItem {
  id: string;
  label: string;
  note: string;
}

export interface Catalog {
  languages: LanguageItem[];
  voices: VoiceItem[];
  live_models: LiveModelItem[];
  drill_modes: DrillModeItem[];
}

export interface Profile {
  learner_name: string;
  target_language: string;
  native_language: string;
  cefr_level: CefrLevel;
  correction_style: CorrectionStyle;
  caption_mode: CaptionMode;
  speaking_speed: SpeakingSpeed;
  voice_name: string;
  live_model: string;
  active_scenario_id: string;
  drill_mode: DrillMode;
  active_material_id: string;
  repeat_mispronounced: boolean;
  instruction_mode: InstructionMode;
  strictness: StrictnessLevel;
  chunked_drills: boolean;
  teaching_style?: TeachingStyle;
}

export interface HealthStats {
  total_vocab: number;
  due_vocab: number;
  corrections: number;
  sessions: number;
  memories: number;
}

export interface Health {
  ok: boolean;
  live_available: boolean;
  default_live_model: string;
  active_live_model: string;
  jev_available?: boolean;
  jev_provider?: string;
  jev_model?: string;
  stats: HealthStats;
}

export interface Scenario {
  id: string;
  title: string;
  subtitle: string;
  role: string;
  setting: string;
  goal: string;
  level_hint: string;
  is_builtin: boolean;
}

export interface VocabItem {
  id: string;
  language: string;
  term: string;
  reading: string;
  translation: string;
  definition?: string;
  lemma?: string;
  part_of_speech?: string;
  example: string;
  context_translation?: string;
  tags: string[];
  ease: number;
  interval_days: number;
  repetitions: number;
  due: boolean;
  state?: "new" | "learning" | "review";
  next_intervals?: Record<ReviewRating, string>;
  next_review_ts: number;
  created_at: string;
}

export interface DictionaryEntry {
  word: string;
  lemma: string;
  part_of_speech: string;
  grammar_note: string;
  pronunciation: string;
  translation: string;
  definition: string;
  context: string;
  context_translation: string;
}

export interface CorrectionItem {
  id: string;
  language: string;
  spoken: string;
  natural: string;
  explanation: string;
  category: string;
  created_at: string;
}

export interface MemoryItem {
  id: string;
  fact: string;
  category: string;
  created_at: string;
}

export interface SessionRecord {
  id: string;
  language: string;
  scenario_id: string;
  scenario_title: string;
  summary: string;
  turns_count: number;
  duration_s: number;
  transcript: Array<{ role: "user" | "tutor"; text: string }>;
  created_at: string;
}

export interface PhraseCardData {
  phrase: string;
  reading?: string;
  translation: string;
  literal?: string;
  note?: string;
}

export interface DrillPromptData {
  drill_title: string;
  step: number;
  total_steps: number;
  phrase_index?: number;
  total_phrases?: number;
  active_phrase?: string;
  german_cue: string;
  english_translation?: string;
  instruction: string;
  focus_words?: string[];
  grammar_focus?: string;
}

export interface PronunciationDrillData {
  word: string;
  syllables: string;
  tip: string;
  meaning?: string;
  attempt: number;
  max_attempts: number;
}

export type ActiveSurface =
  | { kind: "drill_prompt"; data: DrillPromptData }
  | { kind: "pronunciation_drill"; data: PronunciationDrillData }
  | { kind: "phrase_card"; data: PhraseCardData }
  | { kind: "correction"; data: CorrectionItem }
  | { kind: "vocab_saved"; data: VocabItem }
  | { kind: "memory_saved"; data: MemoryItem };
