import { ArrowRight, BookmarkPlus, Check, Eye, EyeOff, Sparkles, Volume2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { ActiveSurface } from "../types";

interface Props {
  surface: ActiveSurface;
  showTranslation: boolean;
  onToggleTranslation: () => void;
  onDismiss: () => void;
  onSavePhrase: (phrase: string, translation: string, reading?: string) => Promise<void>;
  onSayChip: (text: string) => void;
}

export function StudyCard({
  surface,
  showTranslation,
  onToggleTranslation,
  onDismiss,
  onSavePhrase,
  onSayChip,
}: Props) {
  const [saved, setSaved] = useState(false);
  const [fallbackTrans, setFallbackTrans] = useState<string>("");
  const [translating, setTranslating] = useState(false);

  // Reset per-card local state whenever the card content changes
  const cardKey =
    surface.kind === "drill_prompt"
      ? `drill:${surface.data.step}:${surface.data.german_cue}`
      : surface.kind === "phrase_card"
        ? `phrase:${surface.data.phrase}`
        : surface.kind;

  useEffect(() => {
    setSaved(false);
    setFallbackTrans("");
    setTranslating(false);
  }, [cardKey]);

  // If user toggles English ON and a drill card didn't already carry english_translation, fetch it once
  const drillCue = surface.kind === "drill_prompt" ? surface.data.german_cue : "";
  const drillExistingTrans = surface.kind === "drill_prompt" ? (surface.data.english_translation ?? "") : "";

  useEffect(() => {
    if (surface.kind !== "drill_prompt" || !showTranslation || !drillCue || drillExistingTrans || fallbackTrans) {
      return;
    }
    let cancelled = false;
    setTranslating(true);
    void api
      .translate(drillCue, "English")
      .then((res) => {
        if (!cancelled) setFallbackTrans(res.translation);
      })
      .catch(() => {
        if (!cancelled) setFallbackTrans("Could not load English translation right now.");
      })
      .finally(() => {
        if (!cancelled) setTranslating(false);
      });
    return () => {
      cancelled = true;
    };
  }, [surface.kind, showTranslation, drillCue, drillExistingTrans, fallbackTrans]);

  if (surface.kind === "drill_prompt") {
    const { drill_title, step, total_steps, german_cue, instruction, focus_words, grammar_focus } = surface.data;
    const resolvedEnglish = drillExistingTrans || fallbackTrans;

    return (
      <div className="study-card-slot" role="region" aria-label="Speaking drill card">
        <div className="paper-card">
          <div className="card-eyebrow">
            <span>
              {drill_title} · {step}/{total_steps}
            </span>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <button
                className={`trans-toggle ${showTranslation ? "on" : ""}`}
                onClick={onToggleTranslation}
                title={showTranslation ? "Hide English translation" : "Show English translation"}
              >
                {showTranslation ? <EyeOff size={13} /> : <Eye size={13} />}
                {showTranslation ? "Hide EN" : "English"}
              </button>
              <button className="close-x" onClick={onDismiss} aria-label="Dismiss drill card">
                <X size={16} />
              </button>
            </div>
          </div>

          <p className="card-phrase" style={{ fontSize: 22 }}>
            {german_cue}
          </p>

          {showTranslation && (
            <div className="translation-box">
              <span className="translation-label">EN</span>
              <span>{translating ? "Translating…" : resolvedEnglish}</span>
            </div>
          )}

          <p className="card-translation" style={{ fontSize: 14.5, color: "var(--ink-dim)" }}>
            {instruction}
          </p>
          {grammar_focus && (
            <div style={{ marginTop: 10 }}>
              <span className="focus-badge">{grammar_focus}</span>
            </div>
          )}
          {focus_words && focus_words.length > 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 12 }}>
              {focus_words.map((w) => (
                <span key={w} className="word-chip">
                  {w}
                </span>
              ))}
            </div>
          )}
          <div className="card-actions">
            <button
              className="paper-btn"
              onClick={() => onSayChip(`Sprich bitte diesen Satz langsam vor: ${german_cue}`)}
            >
              <Volume2 size={14} /> Hear slowly
            </button>
            <button className="paper-btn primary" onClick={() => onSayChip("Next prompt please.")}>
              Next <ArrowRight size={14} />
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (surface.kind === "phrase_card") {
    const { phrase, reading, translation, literal, note } = surface.data;
    return (
      <div className="study-card-slot" role="region" aria-label="Study phrase card">
        <div className="paper-card">
          <div className="card-eyebrow">
            <span>Phrase Breakdown</span>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <button
                className={`trans-toggle ${showTranslation ? "on" : ""}`}
                onClick={onToggleTranslation}
                title={showTranslation ? "Hide English translation" : "Show English translation"}
              >
                {showTranslation ? <EyeOff size={13} /> : <Eye size={13} />}
                {showTranslation ? "Hide EN" : "English"}
              </button>
              <button className="close-x" onClick={onDismiss} aria-label="Dismiss card">
                <X size={16} />
              </button>
            </div>
          </div>
          <p className="card-phrase">{phrase}</p>
          {reading && <p className="card-reading">{reading}</p>}
          {showTranslation && (
            <div className="translation-box">
              <span className="translation-label">EN</span>
              <span>{translation}</span>
            </div>
          )}
          {showTranslation && literal && <p className="card-literal">Literally: &ldquo;{literal}&rdquo;</p>}
          {note && <p className="card-note">{note}</p>}
          <div className="card-actions">
            <button
              className="paper-btn"
              onClick={() => onSayChip(`Say "${phrase}" slowly so I can practice the pronunciation.`)}
            >
              <Volume2 size={14} /> Hear slowly
            </button>
            <button
              className={`paper-btn ${saved ? "sage" : "primary"}`}
              disabled={saved}
              onClick={async () => {
                await onSavePhrase(phrase, translation, reading);
                setSaved(true);
              }}
            >
              {saved ? <Check size={14} /> : <BookmarkPlus size={14} />}
              {saved ? "Saved to deck" : "Save phrase"}
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (surface.kind === "correction") {
    const item = surface.data;
    return (
      <div className="study-card-slot" role="region" aria-label="Gentle correction card">
        <div className="paper-card">
          <div className="card-eyebrow">
            <span>Natural Upgrade · {item.category}</span>
            <button className="close-x" onClick={onDismiss} aria-label="Dismiss card">
              <X size={16} />
            </button>
          </div>
          <div className="correction-diff">
            <div className="diff-spoken">{item.spoken}</div>
            <div className="diff-natural">{item.natural}</div>
          </div>
          {item.explanation && <p className="card-note">{item.explanation}</p>}
          <div className="card-actions">
            <button
              className="paper-btn primary"
              onClick={() => onSayChip(`Let me try saying "${item.natural}" again — listen to my pronunciation.`)}
            >
              <Volume2 size={14} /> Practice this
            </button>
            <button className="paper-btn" onClick={onDismiss}>
              Got it
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (surface.kind === "vocab_saved") {
    const item = surface.data;
    return (
      <div className="study-card-slot" role="status">
        <div className="paper-card">
          <div className="card-eyebrow">
            <span>Saved to Spaced Repetition</span>
            <button className="close-x" onClick={onDismiss} aria-label="Dismiss card">
              <X size={16} />
            </button>
          </div>
          <p className="card-phrase">{item.term}</p>
          {item.reading && <p className="card-reading">{item.reading}</p>}
          <p className="card-translation">{item.translation}</p>
          {item.example && <p className="card-note">{item.example}</p>}
        </div>
      </div>
    );
  }

  if (surface.kind !== "memory_saved") {
    return null;
  }

  return (
    <div className="study-card-slot" role="status">
      <div className="paper-card">
        <div className="card-eyebrow">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Sparkles size={13} /> Remembered
          </span>
          <button className="close-x" onClick={onDismiss} aria-label="Dismiss card">
            <X size={16} />
          </button>
        </div>
        <p className="card-translation" style={{ marginBottom: 0 }}>
          {surface.data.fact}
        </p>
      </div>
    </div>
  );
}
