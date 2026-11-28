import {
  ArrowLeft,
  ArrowRight,
  BookMarked,
  Languages,
  Layers,
  List,
  MessageCircleQuestion,
  Plus,
  RotateCw,
  Sparkles,
  Trash2,
  Volume2,
} from "lucide-react";
import { useEffect, useState } from "react";
import type { LanguageItem, ReviewRating, VocabItem } from "../types";

const BCP47_MAP: Record<string, string> = {
  de: "de-DE",
  fr: "fr-FR",
  es: "es-ES",
  it: "it-IT",
  pt: "pt-PT",
  da: "da-DK",
  ja: "ja-JP",
  ko: "ko-KR",
  zh: "zh-CN",
  en: "en-US",
};

function speakCardTerm(text: string, langCode: string) {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.lang = BCP47_MAP[langCode] ?? langCode;
  u.rate = 0.85;
  window.speechSynthesis.speak(u);
}

interface Props {
  vocab: VocabItem[];
  targetLanguage: LanguageItem;
  baseLanguage: LanguageItem;
  connected: boolean;
  onReviewVocab: (id: string, rating: ReviewRating) => Promise<void>;
  onAddVocab: (term: string, translation: string, reading: string) => Promise<void>;
  onDeleteVocab: (id: string) => Promise<void>;
  onAskSamanthaUsage: (card: VocabItem) => void;
  onQuizFlashcards: (cards: VocabItem[]) => void;
  onOpenNotebook: () => void;
}

export function FlashcardsStage({
  vocab,
  targetLanguage,
  baseLanguage,
  connected,
  onReviewVocab,
  onAddVocab,
  onDeleteVocab,
  onAskSamanthaUsage,
  onQuizFlashcards,
  onOpenNotebook,
}: Props) {
  const [view, setView] = useState<"flashcards" | "list">("flashcards");
  const [dueOnly, setDueOnly] = useState(false);
  const [cardIdx, setCardIdx] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [showHint, setShowHint] = useState(false);
  const [showCtxTrans, setShowCtxTrans] = useState(false);
  const [adding, setAdding] = useState(false);
  const [newTerm, setNewTerm] = useState("");
  const [newReading, setNewReading] = useState("");
  const [newTrans, setNewTrans] = useState("");

  const baseTag = baseLanguage.code.toUpperCase();
  const visible = dueOnly ? vocab.filter((v) => v.due) : vocab;
  const dueCount = vocab.filter((v) => v.due).length;
  const newCount = vocab.filter((v) => v.state === "new" || (v.repetitions === 0 && v.interval_days === 0)).length;
  const learningCount = vocab.filter((v) => v.state === "learning").length;
  const safeIdx = visible.length > 0 ? Math.min(cardIdx, visible.length - 1) : 0;
  const activeCard = visible[safeIdx] ?? null;

  const goCard = (delta: number) => {
    if (visible.length === 0) return;
    setCardIdx((prev) => (prev + delta + visible.length) % visible.length);
    setFlipped(false);
    setShowHint(false);
    setShowCtxTrans(false);
  };

  const handleRate = async (rating: ReviewRating) => {
    if (!activeCard) return;
    await onReviewVocab(activeCard.id, rating);
    setFlipped(false);
    setShowHint(false);
    setShowCtxTrans(false);
    if (!dueOnly && visible.length > 1) {
      setCardIdx((prev) => (prev + 1) % visible.length);
    }
  };

  useEffect(() => {
    if (view !== "flashcards" || adding || !activeCard) return;
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
      if (e.code === "Space") {
        e.preventDefault();
        setFlipped((f) => !f);
      } else if (flipped) {
        if (e.key === "1") void handleRate("again");
        else if (e.key === "2") void handleRate("hard");
        else if (e.key === "3") void handleRate("good");
        else if (e.key === "4") void handleRate("easy");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, adding, activeCard?.id, flipped]);

  return (
    <div className="adaptive-list">
      {/* Companion Hint Banner */}
      <div className="adaptive-banner" style={{ padding: "11px 14px" }}>
        <div>
          <strong>Anki Flashcards — Samantha AI is right beside you</strong>
          <p style={{ margin: "2px 0 0", fontSize: 12.2 }}>
            Flip cards at your own pace. Ask Samantha AI aloud anytime about usage, nuance, or example sentences — or tap{" "}
            <em>Ask usage</em> on any card.
          </p>
        </div>
        <button type="button" className="paper-btn" onClick={onOpenNotebook} title="Open Upgrades, Memories & Sessions">
          <BookMarked size={13} /> Notebook
        </button>
      </div>

      {/* Sub-toolbar */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <button
            type="button"
            className={`paper-btn ${view === "flashcards" ? "primary" : ""}`}
            onClick={() => {
              setView("flashcards");
              setFlipped(false);
            }}
          >
            <Layers size={13} /> Study Cards
          </button>
          <button
            type="button"
            className={`paper-btn ${view === "list" ? "primary" : ""}`}
            onClick={() => setView("list")}
          >
            <List size={13} /> List ({vocab.length})
          </button>
          <button
            type="button"
            className={`paper-btn ${dueOnly ? "primary" : ""}`}
            onClick={() => {
              setDueOnly((v) => !v);
              setCardIdx(0);
              setFlipped(false);
            }}
          >
            Due ({dueCount})
          </button>
        </div>
        <button type="button" className="paper-btn" onClick={() => setAdding((v) => !v)}>
          <Plus size={13} /> Add word
        </button>
      </div>

      {adding && (
        <form
          className="ledger-card"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!newTerm.trim() || !newTrans.trim()) return;
            await onAddVocab(newTerm.trim(), newTrans.trim(), newReading.trim());
            setNewTerm("");
            setNewReading("");
            setNewTrans("");
            setAdding(false);
          }}
        >
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
            <div className="field-group" style={{ marginBottom: 8 }}>
              <label>{targetLanguage.name} word / phrase</label>
              <input className="field-input" value={newTerm} onChange={(e) => setNewTerm(e.target.value)} required />
            </div>
            <div className="field-group" style={{ marginBottom: 8 }}>
              <label>{baseLanguage.name} meaning</label>
              <input className="field-input" value={newTrans} onChange={(e) => setNewTrans(e.target.value)} required />
            </div>
          </div>
          <div className="field-group" style={{ marginBottom: 10 }}>
            <label>IPA / reading (optional)</label>
            <input
              className="field-input"
              value={newReading}
              onChange={(e) => setNewReading(e.target.value)}
              placeholder="/aʊs/ or phonetic guide"
            />
          </div>
          <button type="submit" className="paper-btn primary">
            Save flashcard
          </button>
        </form>
      )}

      {visible.length === 0 ? (
        <div className="ws-empty" style={{ padding: "36px 20px" }}>
          <Layers size={26} style={{ opacity: 0.45, marginBottom: 10 }} />
          <p style={{ margin: 0, color: "var(--ink-dim)", fontSize: 14, lineHeight: 1.55 }}>
            No flashcards {dueOnly ? "due right now" : "saved yet"}.<br />
            Click any word in <strong>Teach</strong> or <strong>Shadow</strong> to inspect its IPA &amp; dictionary
            meaning and save it here!
          </p>
        </div>
      ) : view === "flashcards" && activeCard ? (
        <div className="fc-deck">
          <div className="anki-stats-bar">
            <span className="anki-stat new">{newCount} New</span>
            <span className="anki-stat learn">{learningCount} Learning</span>
            <span className="anki-stat due">{dueCount} Due</span>
            <span className="anki-stat ease">Ease {Math.round(activeCard.ease * 100)}%</span>
          </div>

          <div className="fc-top-meta">
            <span className="drill-step-num">
              CARD {safeIdx + 1} / {visible.length}
              {activeCard.due ? " · DUE" : ` · NEXT IN ${Math.max(1, Math.round(activeCard.interval_days))}D`}
            </span>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              <button
                type="button"
                className="paper-btn"
                style={{ padding: "4px 10px", fontSize: 12 }}
                onClick={() => onAskSamanthaUsage(activeCard)}
                title="Ask Samantha AI to explain how to use this word naturally with examples"
              >
                <MessageCircleQuestion size={13} /> Ask usage
              </button>
              <button
                type="button"
                className="paper-btn"
                style={{ padding: "4px 10px", fontSize: 12 }}
                onClick={() => onQuizFlashcards(visible.slice(0, 6))}
              >
                <Sparkles size={12} /> {connected ? "Quiz me aloud" : "Voice quiz"}
              </button>
            </div>
          </div>

          <div
            className={`fc-card ${flipped ? "is-flipped" : ""}`}
            onClick={() => setFlipped((f) => !f)}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                setFlipped((f) => !f);
              }
            }}
          >
            {!flipped ? (
              <div className="fc-front">
                <div style={{ display: "flex", justifyContent: "center", alignItems: "center", gap: 10 }}>
                  <div className="fc-term">{activeCard.term}</div>
                  <button
                    type="button"
                    className="paper-btn"
                    style={{ padding: "4px 9px", fontSize: 11.5 }}
                    title="Listen to pronunciation"
                    onClick={(e) => {
                      e.stopPropagation();
                      speakCardTerm(activeCard.term, targetLanguage.code);
                    }}
                  >
                    <Volume2 size={13} />
                  </button>
                </div>
                <div className="fc-meta-pills">
                  {activeCard.reading && <span className="dict-pron">{activeCard.reading}</span>}
                  {activeCard.part_of_speech && <span className="dict-pos">{activeCard.part_of_speech}</span>}
                  {activeCard.lemma && activeCard.lemma.toLowerCase() !== activeCard.term.toLowerCase() && (
                    <span className="dict-lemma">{activeCard.lemma}</span>
                  )}
                </div>

                {activeCard.example && (
                  <div style={{ marginTop: 14 }} onClick={(e) => e.stopPropagation()}>
                    {showHint ? (
                      <p className="fc-hint-text">&ldquo;{activeCard.example}&rdquo;</p>
                    ) : (
                      <button
                        type="button"
                        className="paper-btn"
                        style={{ fontSize: 12, padding: "4px 10px" }}
                        onClick={() => setShowHint(true)}
                      >
                        Show context hint
                      </button>
                    )}
                  </div>
                )}

                <div className="fc-flip-cue">
                  <RotateCw size={12} /> Click or press Space to reveal answer
                </div>
              </div>
            ) : (
              <div className="fc-back">
                <div className="fc-back-head">
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <strong>{activeCard.term}</strong>
                    {activeCard.reading && <span className="dict-pron">{activeCard.reading}</span>}
                    {activeCard.lemma && activeCard.lemma.toLowerCase() !== activeCard.term.toLowerCase() && (
                      <span className="dict-lemma">{activeCard.lemma}</span>
                    )}
                  </div>
                  <button
                    type="button"
                    className="paper-btn"
                    style={{ padding: "4px 8px", fontSize: 11.5 }}
                    onClick={(e) => {
                      e.stopPropagation();
                      speakCardTerm(activeCard.term, targetLanguage.code);
                    }}
                  >
                    <Volume2 size={12} /> Listen
                  </button>
                </div>

                <div className="fc-translation">{activeCard.translation}</div>
                {activeCard.definition && <p className="fc-definition">{activeCard.definition}</p>}

                {activeCard.example && (
                  <div className="fc-context-box" onClick={(e) => e.stopPropagation()}>
                    <div style={{ fontSize: 13.5, lineHeight: 1.48, color: "var(--ink)" }}>
                      {activeCard.example}
                      {activeCard.context_translation && (
                        <button
                          type="button"
                          className={`inline-trans-btn ${showCtxTrans ? "active" : ""}`}
                          onClick={() => setShowCtxTrans((v) => !v)}
                        >
                          <Languages size={10} />
                          <span>{baseTag}</span>
                        </button>
                      )}
                    </div>
                    {showCtxTrans && activeCard.context_translation && (
                      <div style={{ marginTop: 6, fontSize: 12.5, color: "var(--ink-dim)", lineHeight: 1.45 }}>
                        {activeCard.context_translation}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          {flipped ? (
            <div className="anki-rate-grid">
              {(
                [
                  ["again", "Again", "1", "again"],
                  ["hard", "Hard", "2", "hard"],
                  ["good", "Good", "3", "good"],
                  ["easy", "Easy", "4", "easy"],
                ] as const
              ).map(([rating, label, shortcut, cls]) => (
                <button
                  key={rating}
                  type="button"
                  className={`anki-rate-btn ${cls}`}
                  onClick={() => void handleRate(rating)}
                >
                  <strong>{label}</strong>
                  <span className="anki-ivl">{activeCard.next_intervals?.[rating] ?? ""}</span>
                  <kbd className="anki-kbd">{shortcut}</kbd>
                </button>
              ))}
            </div>
          ) : (
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 12 }}>
              <button type="button" className="paper-btn" onClick={() => goCard(-1)} disabled={visible.length <= 1}>
                <ArrowLeft size={13} /> Prev
              </button>
              <button type="button" className="paper-btn primary" onClick={() => setFlipped(true)}>
                Show Answer
              </button>
              <button type="button" className="paper-btn" onClick={() => goCard(1)} disabled={visible.length <= 1}>
                Next <ArrowRight size={13} />
              </button>
            </div>
          )}
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {visible.map((v) => (
            <div key={v.id} className={`ledger-card ${v.due ? "ledger-card-due" : ""}`} style={{ marginBottom: 0 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                <div>
                  <strong style={{ fontSize: 15.5 }}>{v.term}</strong>
                  {v.reading && <span style={{ marginLeft: 8, fontSize: 12, color: "var(--coral)" }}>{v.reading}</span>}
                  <div style={{ fontSize: 13.5, color: "var(--ink-dim)", marginTop: 2 }}>{v.translation}</div>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <button
                    type="button"
                    className="paper-btn"
                    style={{ padding: "4px 9px", fontSize: 11.5 }}
                    onClick={() => onAskSamanthaUsage(v)}
                  >
                    <MessageCircleQuestion size={12} /> Usage
                  </button>
                  <button
                    type="button"
                    className="close-x"
                    title="Delete card"
                    onClick={() => void onDeleteVocab(v.id)}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
