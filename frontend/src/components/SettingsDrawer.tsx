import { Check, RefreshCw, X } from "lucide-react";
import { useEffect, useState } from "react";
import type {
  CaptionMode,
  Catalog,
  CefrLevel,
  CorrectionStyle,
  Health,
  InstructionMode,
  Profile,
  SpeakingSpeed,
  StrictnessLevel,
  TeachingStyle,
} from "../types";

const TEACHING_STYLE_DESC: Record<TeachingStyle, string> = {
  simple_metaphors: "Everyday plain language + vivid metaphors — skips intimidating grammar jargon unless you ask.",
  balanced: "Warm, clear explanations with light grammar labels and practical analogies.",
  exam_precise: "Crisp linguistic terminology (case names, clause rules) tailored for Goethe/telc exam prep.",
};

const STRICTNESS_DESC: Record<StrictnessLevel, string> = {
  gentle: "Only stops for errors that confuse meaning; max 2 word retries.",
  balanced: "Catches umlauts, ch/r/z/sch, endings & stress; drills mispronounced words one-by-one (max 3 retries).",
  strict: "High-precision dialect coach: checks vowel length, ich/ach-Laut & rhythm (up to 4 retries per word).",
  native: "Near-native prosody, cadence, and crystal-clear German before passing any phrase.",
};

interface Props {
  profile: Profile;
  catalog: Catalog;
  health: Health | null;
  connected: boolean;
  onApply: (patch: Partial<Profile>, reconnectLive: boolean) => Promise<void>;
  onClose: () => void;
}

const LEVELS: CefrLevel[] = ["A1", "A2", "B1", "B2", "C1", "C2"];

export function SettingsDrawer({ profile, catalog, health, connected, onApply, onClose }: Props) {
  const [draft, setDraft] = useState<Profile>(profile);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setDraft(profile);
  }, [profile]);

  const isDirty = JSON.stringify(draft) !== JSON.stringify(profile);

  const needsReconnect =
    connected &&
    (draft.voice_name !== profile.voice_name ||
      draft.learner_name !== profile.learner_name ||
      draft.live_model !== profile.live_model ||
      draft.target_language !== profile.target_language ||
      draft.native_language !== profile.native_language ||
      draft.cefr_level !== profile.cefr_level ||
      draft.speaking_speed !== profile.speaking_speed ||
      draft.correction_style !== profile.correction_style ||
      draft.instruction_mode !== profile.instruction_mode ||
      draft.strictness !== profile.strictness ||
      draft.chunked_drills !== profile.chunked_drills ||
      draft.teaching_style !== profile.teaching_style);

  const handleSave = async () => {
    setSaving(true);
    try {
      await onApply(draft, needsReconnect);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="overlay-backdrop" onClick={onClose}>
      <div className="drawer" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-head">
          <h2>Voice &amp; Learning Settings</h2>
          <button className="close-x" onClick={onClose} aria-label="Close settings">
            <X size={18} />
          </button>
        </div>

        <div className="drawer-body">
          <div className="ledger-card" style={{ marginBottom: 12 }}>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-dim)", marginBottom: 4 }}>
              GEMINI LIVE STATUS
            </div>
            <div
              style={{
                fontSize: 14.5,
                fontWeight: 500,
                color: health?.live_available ? "var(--sage)" : "var(--mustard)",
              }}
            >
              {health?.live_available
                ? `Connected · ${health.active_live_model}`
                : "Demo Mode (add GEMINI_API_KEY in .env for live native audio)"}
            </div>
          </div>

          <div className="ledger-card" style={{ marginBottom: 20 }}>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-dim)", marginBottom: 4 }}>
              JEV DECISION LAYER (SYSTEM 1)
            </div>
            <div
              style={{
                fontSize: 13.5,
                fontWeight: 500,
                color: health?.jev_available ? "var(--sage)" : "var(--ink-dim)",
              }}
            >
              {health?.jev_available
                ? `Active · ${health.jev_provider === "openrouter" ? "OpenRouter" : "TypeSafe AI"} (${health.jev_model})`
                : "Standby — add TYPESAFE_API_KEY or OPENROUTER_API_KEY in .env to enable fast System-1 material routing & segment selection"}
            </div>
          </div>

          <div className="field-group">
            <label>Your name (Samantha AI will greet &amp; address you by name)</label>
            <input
              className="field-input"
              value={draft.learner_name}
              onChange={(e) => setDraft((d) => ({ ...d, learner_name: e.target.value }))}
              placeholder="e.g., Ricky"
            />
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <div className="field-group">
              <label>Base language (I speak)</label>
              <select
                className="field-select"
                value={draft.native_language}
                onChange={(e) => setDraft((d) => ({ ...d, native_language: e.target.value }))}
              >
                {catalog.languages.map((lang) => (
                  <option key={lang.code} value={lang.code}>
                    {lang.name} ({lang.native})
                  </option>
                ))}
              </select>
            </div>

            <div className="field-group">
              <label>Target language (Learning)</label>
              <select
                className="field-select"
                value={draft.target_language}
                onChange={(e) => setDraft((d) => ({ ...d, target_language: e.target.value }))}
              >
                {catalog.languages.map((lang) => (
                  <option key={lang.code} value={lang.code}>
                    {lang.name} ({lang.native})
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="field-group">
            <label>CEFR level</label>
            <div className="chip-grid">
              {LEVELS.map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  className={`option-chip ${draft.cefr_level === lvl ? "selected" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, cefr_level: lvl }))}
                >
                  {lvl}
                </button>
              ))}
            </div>
          </div>

          <div className="field-group">
            <label>Speaking pace</label>
            <div className="chip-grid">
              {(
                [
                  ["slow", "Slow & clear"],
                  ["normal", "Natural"],
                  ["native", "Full native"],
                ] as Array<[SpeakingSpeed, string]>
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`option-chip ${draft.speaking_speed === id ? "selected" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, speaking_speed: id }))}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="field-group">
            <label>Pronunciation strictness</label>
            <div className="chip-grid">
              {(
                [
                  ["gentle", "Gentle"],
                  ["balanced", "Balanced"],
                  ["strict", "Strict"],
                  ["native", "Native"],
                ] as Array<[StrictnessLevel, string]>
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`option-chip ${(draft.strictness ?? "balanced") === id ? "selected" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, strictness: id }))}
                >
                  {label}
                </button>
              ))}
            </div>
            <p style={{ margin: "6px 0 0", fontSize: 12, color: "var(--ink-dim)" }}>
              {STRICTNESS_DESC[draft.strictness ?? "balanced"]}
            </p>
          </div>

          <div className="field-group">
            <label>Phrase-by-phrase breaking (Stück für Stück)</label>
            <div className="chip-grid">
              <button
                type="button"
                className={`option-chip ${(draft.chunked_drills ?? true) ? "selected" : ""}`}
                onClick={() => setDraft((d) => ({ ...d, chunked_drills: true }))}
              >
                Phrase by phrase → Full sentence
              </button>
              <button
                type="button"
                className={`option-chip ${!(draft.chunked_drills ?? true) ? "selected" : ""}`}
                onClick={() => setDraft((d) => ({ ...d, chunked_drills: false }))}
              >
                Full sentences directly
              </button>
            </div>
          </div>

          <div className="field-group">
            <label>Teaching &amp; explanation style</label>
            <div className="chip-grid">
              {(
                [
                  ["simple_metaphors", "Simple & Metaphors"],
                  ["balanced", "Balanced Tutor"],
                  ["exam_precise", "Grammar-Precise"],
                ] as Array<[TeachingStyle, string]>
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`option-chip ${(draft.teaching_style ?? "simple_metaphors") === id ? "selected" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, teaching_style: id }))}
                >
                  {label}
                </button>
              ))}
            </div>
            <p style={{ margin: "6px 0 0", fontSize: 12, color: "var(--ink-dim)" }}>
              {TEACHING_STYLE_DESC[draft.teaching_style ?? "simple_metaphors"]}
            </p>
          </div>

          <div className="field-group">
            <label>Correction style</label>
            <div className="chip-grid">
              {(
                [
                  ["gentle_recast", "Gentle recast"],
                  ["ask_first", "Flow first"],
                  ["direct_coach", "Pronunciation coach"],
                ] as Array<[CorrectionStyle, string]>
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`option-chip ${draft.correction_style === id ? "selected" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, correction_style: id }))}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="field-group">
            <label>Coaching instruction language</label>
            <div className="chip-grid">
              {(
                [
                  ["de_only", "German (ask in EN anytime)"],
                  ["bilingual_voice", "Voice DE → EN"],
                ] as Array<[InstructionMode, string]>
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`option-chip ${(draft.instruction_mode ?? "de_only") === id ? "selected" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, instruction_mode: id }))}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="field-group">
            <label>On-screen captions</label>
            <div className="chip-grid">
              {(
                [
                  ["off", "Audio only"],
                  ["target", "Target language"],
                  ["bilingual", "Live transcripts"],
                ] as Array<[CaptionMode, string]>
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`option-chip ${draft.caption_mode === id ? "selected" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, caption_mode: id }))}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="field-group">
            <label>Samantha AI&apos;s voice</label>
            <div className="chip-grid">
              {catalog.voices.map((v) => (
                <button
                  key={v.id}
                  type="button"
                  className={`option-chip ${draft.voice_name === v.id ? "selected" : ""}`}
                  onClick={() => setDraft((d) => ({ ...d, voice_name: v.id }))}
                  title={v.character}
                >
                  {v.label}
                </button>
              ))}
            </div>
            <p style={{ margin: "6px 0 0", fontSize: 12, color: "var(--ink-dim)" }}>
              {catalog.voices.find((v) => v.id === draft.voice_name)?.character}
            </p>
          </div>

          <div className="field-group">
            <label>Gemini Live model</label>
            <select
              className="field-select"
              value={draft.live_model}
              onChange={(e) => setDraft((d) => ({ ...d, live_model: e.target.value }))}
            >
              <option value="">Default from .env ({health?.default_live_model ?? "auto"})</option>
              {catalog.live_models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label} — {m.id}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Sticky Apply Footer */}
        <div className="drawer-footer">
          <button type="button" className="paper-btn" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button
            type="button"
            className="paper-btn primary"
            onClick={() => void handleSave()}
            disabled={saving}
          >
            {needsReconnect ? <RefreshCw size={14} /> : <Check size={14} />}
            {saving
              ? "Applying..."
              : needsReconnect
                ? "Save & Apply (Reconnect Voice)"
                : isDirty
                  ? "Save & Apply Settings"
                  : "Done"}
          </button>
        </div>
      </div>
    </div>
  );
}
