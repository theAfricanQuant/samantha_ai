import {
  ArrowLeft,
  ArrowRight,
  Languages,
  Layers,
  List,
  Plus,
  RotateCw,
  Sparkles,
  Trash2,
  Volume2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import type { CorrectionItem, MemoryItem, ReviewRating, SessionRecord, VocabItem } from "../types";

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
  corrections: CorrectionItem[];
  memories: MemoryItem[];
  sessions: SessionRecord[];
  initialFlashcards?: boolean;
  connected?: boolean;
  targetLangCode?: string;
  baseTag?: string;
  onReviewVocab: (id: string, rating: ReviewRating) => Promise<void>;
  onAddVocab: (term: string, translation: string, reading: string) => Promise<void>;
  onDeleteVocab: (id: string) => Promise<void>;
  onDeleteCorrection: (id: string) => Promise<void>;
  onAddMemory: (fact: string) => Promise<void>;
  onDeleteMemory: (id: string) => Promise<void>;
  onQuizFlashcards?: (cards: VocabItem[]) => void;
  onClose: () => void;
}

type Tab = "vocab" | "corrections" | "memories" | "sessions";
type VocabView = "flashcards" | "list";

export function LedgerDrawer({
  vocab,
  corrections,
  memories,
  sessions,
  initialFlashcards = true,
  connected = false,
  targetLangCode = "de",
  baseTag = "EN",
  onReviewVocab,
  onAddVocab,
  onDeleteVocab,
  onDeleteCorrection,
  onAddMemory,
  onDeleteMemory,
  onQuizFlashcards,
  onClose,
}: Props) {
  const [tab, setTab] = useState<Tab>("vocab");
  const [vocabView, setVocabView] = useState<VocabView>(initialFlashcards ? "flashcards" : "list");
  const [dueOnly, setDueOnly] = useState(false);
  const [cardIdx, setCardIdx] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [showHint, setShowHint] = useState(false);
  const [showCardCtxTrans, setShowCardCtxTrans] = useState(false);
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const [newTerm, setNewTerm] = useState("");
  const [newReading, setNewReading] = useState("");
  const [newTrans, setNewTrans] = useState("");
  const [newMem, setNewMem] = useState("");
  const [addingVocab, setAddingVocab] = useState(false);

  const visibleVocab = dueOnly ? vocab.filter((v) => v.due) : vocab;
  const dueCount = vocab.filter((v) => v.due).length;
  const newCount = vocab.filter((v) => v.state === "new" || (v.repetitions === 0 && v.interval_days === 0)).length;
  const learningCount = vocab.filter((v) => v.state === "learning").length;
  const safeCardIdx = visibleVocab.length > 0 ? Math.min(cardIdx, visibleVocab.length - 1) : 0;
  const activeCard = visibleVocab[safeCardIdx] ?? null;

  const goCard = (delta: number) => {
    if (visibleVocab.length === 0) return;
    setCardIdx((prev) => (prev + delta + visibleVocab.length) % visibleVocab.length);
    setFlipped(false);
    setShowHint(false);
    setShowCardCtxTrans(false);
  };

  const handleFlashcardRate = async (rating: ReviewRating) => {
    if (!activeCard) return;
    await onReviewVocab(activeCard.id, rating);
    setFlipped(false);
    setShowHint(false);
    setShowCardCtxTrans(false);
    if (!dueOnly && visibleVocab.length > 1) {
      setCardIdx((prev) => (prev + 1) % visibleVocab.length);
    }
  };

  // Classic Anki keyboard shortcuts: Space = Flip, 1 = Again, 2 = Hard, 3 = Good, 4 = Easy
  useEffect(() => {
    if (tab !== "vocab" || vocabView !== "flashcards" || addingVocab || !activeCard) return;
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
      if (e.code === "Space") {
        e.preventDefault();
        setFlipped((f) => !f);
      } else if (flipped) {
        if (e.key === "1") void handleFlashcardRate("again");
        else if (e.key === "2") void handleFlashcardRate("hard");
        else if (e.key === "3") void handleFlashcardRate("good");
        else if (e.key === "4") void handleFlashcardRate("easy");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, vocabView, addingVocab, activeCard?.id, flipped]);

  return (
    <div className="overlay-backdrop" onClick={onClose}>
      <div className="drawer" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-head">
          <h2>Flashcards &amp; Study Notebook</h2>
          <button className="close-x" onClick={onClose} aria-label="Close flashcards">
            <X size={18} />
          </button>
        </div>

        <div className="drawer-body">
          <div className="tab-row">
            <button className={`tab-btn ${tab === "vocab" ? "active" : ""}`} onClick={() => setTab("vocab")}>
              Flashcards ({vocab.length})
            </button>
            <button
              className={`tab-btn ${tab === "corrections" ? "active" : ""}`}
              onClick={() => setTab("corrections")}
            >
              Upgrades ({corrections.length})
            </button>
            <button className={`tab-btn ${tab === "memories" ? "active" : ""}`} onClick={() => setTab("memories")}>
              Memories ({memories.length})
            </button>
            <button className={`tab-btn ${tab === "sessions" ? "active" : ""}`} onClick={() => setTab("sessions")}>
              Sessions ({sessions.length})
            </button>
          </div>

          {tab === "vocab" && (
            <div>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexWrap: "wrap",
                  gap: 8,
                  marginBottom: 14,
                }}
              >
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <button
                    className={`paper-btn ${vocabView === "flashcards" ? "primary" : ""}`}
                    onClick={() => {
                      setVocabView("flashcards");
                      setFlipped(false);
                    }}
                  >
                    <Layers size={13} /> Study Cards
                  </button>
                  <button
                    className={`paper-btn ${vocabView === "list" ? "primary" : ""}`}
                    onClick={() => setVocabView("list")}
                  >
                    <List size={13} /> List
                  </button>
                  <button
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
                <button className="paper-btn" onClick={() => setAddingVocab((v) => !v)}>
                  <Plus size={14} /> Add word
                </button>
              </div>

              {addingVocab && (
                <form
                  className="ledger-card"
                  style={{ marginBottom: 14 }}
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!newTerm.trim() || !newTrans.trim()) return;
                    await onAddVocab(newTerm.trim(), newTrans.trim(), newReading.trim());
                    setNewTerm("");
                    setNewReading("");
                    setNewTrans("");
                    setAddingVocab(false);
                  }}
                >
                  <div className="field-group">
                    <label>Word or phrase</label>
                    <input className="field-input" value={newTerm} onChange={(e) => setNewTerm(e.target.value)} required />
                  </div>
                  <div className="field-group">
                    <label>Phonetic / reading (optional)</label>
                    <input
                      className="field-input"
                      value={newReading}
                      onChange={(e) => setNewReading(e.target.value)}
                      placeholder="IPA, pinyin, furigana..."
                    />
                  </div>
                  <div className="field-group">
                    <label>Translation</label>
                    <input className="field-input" value={newTrans} onChange={(e) => setNewTrans(e.target.value)} required />
                  </div>
                  <button type="submit" className="paper-btn primary">
                    Save card
                  </button>
                </form>
              )}

              {visibleVocab.length === 0 ? (
                <div className="empty-state">
                  No flashcards {dueOnly ? "due right now" : "yet"}.<br />
                  Click any word in your study passage to view its dictionary meaning and save it as a flashcard!
                </div>
              ) : vocabView === "flashcards" && activeCard ? (
                <div className="fc-deck">
                  {/* Anki-style SRS Queue Summary */}
                  <div className="anki-stats-bar">
                    <span className="anki-stat new">{newCount} New</span>
                    <span className="anki-stat learn">{learningCount} Learning</span>
                    <span className="anki-stat due">{dueCount} Due</span>
                    <span className="anki-stat ease">Ease {Math.round(activeCard.ease * 100)}%</span>
                  </div>

                  <div className="fc-topbar">
                    <span className="fc-counter">
                      Card {safeCardIdx + 1} / {visibleVocab.length}
                    </span>
                    <span
                      className="fc-status"
                      style={{ color: activeCard.due ? "var(--coral-deep)" : "var(--sage)" }}
                    >
                      {activeCard.state === "new"
                        ? "NEW CARD"
                        : activeCard.due
                          ? "DUE FOR REVIEW"
                          : `NEXT IN ${Math.max(1, Math.round(activeCard.interval_days))}D`}
                    </span>
                  </div>

                  <div
                    className={`fc-card ${flipped ? "is-flipped" : ""}`}
                    onClick={() => setFlipped((f) => !f)}
                    role="button"
                    tabIndex={0}
                  >
                    {!flipped ? (
                      <div className="fc-face fc-front">
                        <div className="fc-term">{activeCard.term}</div>
                        <div className="fc-meta-pills">
                          {activeCard.lemma && activeCard.lemma.toLowerCase() !== activeCard.term.toLowerCase() && (
                            <span className="dict-lemma">{activeCard.lemma}</span>
                          )}
                          {activeCard.part_of_speech && (
                            <span className="dict-pos">{activeCard.part_of_speech}</span>
                          )}
                          {activeCard.reading && <span className="dict-pron">{activeCard.reading}</span>}
                          <button
                            type="button"
                            className="dict-hear-btn"
                            onClick={(e) => {
                              e.stopPropagation();
                              speakCardTerm(activeCard.term, targetLangCode);
                            }}
                            title={`Listen to "${activeCard.term}"`}
                          >
                            <Volume2 size={12} /> Listen
                          </button>
                        </div>

                        {activeCard.example && (
                          <div style={{ marginTop: 16 }} onClick={(e) => e.stopPropagation()}>
                            {showHint ? (
                              <p className="fc-hint-text">{activeCard.example}</p>
                            ) : (
                              <button
                                type="button"
                                className="paper-btn"
                                style={{ fontSize: 12 }}
                                onClick={() => setShowHint(true)}
                              >
                                Show context sentence
                              </button>
                            )}
                          </div>
                        )}

                        <div className="fc-flip-cue">
                          <RotateCw size={12} /> Click card or press <kbd className="anki-kbd">Space</kbd> to flip
                        </div>
                      </div>
                    ) : (
                      <div className="fc-face fc-back">
                        <div className="fc-back-head">
                          <strong>{activeCard.term}</strong>
                          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                            {activeCard.reading && <span className="dict-pron">{activeCard.reading}</span>}
                            <button
                              type="button"
                              className="dict-hear-btn"
                              onClick={(e) => {
                                e.stopPropagation();
                                speakCardTerm(activeCard.term, targetLangCode);
                              }}
                            >
                              <Volume2 size={12} />
                            </button>
                          </div>
                        </div>
                        <div className="fc-translation">{activeCard.translation}</div>
                        {activeCard.definition && <p className="fc-definition">{activeCard.definition}</p>}
                        {activeCard.tags.length > 0 && (
                          <div className="dict-grammar" style={{ marginTop: 6 }}>
                            {activeCard.tags.join(" · ")}
                          </div>
                        )}
                        {activeCard.example && (
                          <div className="fc-context-box" onClick={(e) => e.stopPropagation()}>
                            <div className="dict-eyebrow" style={{ marginBottom: 4 }}>
                              CONTEXT
                            </div>
                            <p className="dict-context-target" style={{ fontSize: 13.5 }}>
                              {activeCard.example}
                              {activeCard.context_translation && (
                                <button
                                  type="button"
                                  className={`inline-trans-btn ${showCardCtxTrans ? "active" : ""}`}
                                  onClick={() => setShowCardCtxTrans((v) => !v)}
                                  title="Toggle context translation"
                                >
                                  <Languages size={10} />
                                  <span>{baseTag}</span>
                                </button>
                              )}
                            </p>
                            {showCardCtxTrans && activeCard.context_translation && (
                              <p className="dict-context-trans" style={{ fontSize: 13 }}>
                                {activeCard.context_translation}
                              </p>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>

                  {flipped ? (
                    <div className="anki-rate-grid">
                      <button
                        className="anki-rate-btn again"
                        onClick={() => void handleFlashcardRate("again")}
                        title="Shortcut: 1"
                      >
                        <span className="anki-ivl">{activeCard.next_intervals?.again ?? "10m"}</span>
                        <strong>Again</strong>
                        <kbd className="anki-kbd">1</kbd>
                      </button>
                      <button
                        className="anki-rate-btn hard"
                        onClick={() => void handleFlashcardRate("hard")}
                        title="Shortcut: 2"
                      >
                        <span className="anki-ivl">{activeCard.next_intervals?.hard ?? "12h"}</span>
                        <strong>Hard</strong>
                        <kbd className="anki-kbd">2</kbd>
                      </button>
                      <button
                        className="anki-rate-btn good"
                        onClick={() => void handleFlashcardRate("good")}
                        title="Shortcut: 3"
                      >
                        <span className="anki-ivl">{activeCard.next_intervals?.good ?? "1d"}</span>
                        <strong>Good</strong>
                        <kbd className="anki-kbd">3</kbd>
                      </button>
                      <button
                        className="anki-rate-btn easy"
                        onClick={() => void handleFlashcardRate("easy")}
                        title="Shortcut: 4"
                      >
                        <span className="anki-ivl">{activeCard.next_intervals?.easy ?? "4d"}</span>
                        <strong>Easy</strong>
                        <kbd className="anki-kbd">4</kbd>
                      </button>
                    </div>
                  ) : (
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 12 }}>
                      <button className="paper-btn" onClick={() => goCard(-1)} disabled={visibleVocab.length <= 1}>
                        <ArrowLeft size={13} /> Prev
                      </button>
                      <button className="paper-btn primary" onClick={() => setFlipped(true)}>
                        Show Answer
                      </button>
                      <button className="paper-btn" onClick={() => goCard(1)} disabled={visibleVocab.length <= 1}>
                        Next <ArrowRight size={13} />
                      </button>
                    </div>
                  )}

                  {onQuizFlashcards && visibleVocab.length > 0 && (
                    <button
                      type="button"
                      className="paper-btn"
                      style={{ width: "100%", justifyContent: "center", marginTop: 14 }}
                      onClick={() => {
                        onQuizFlashcards(visibleVocab.slice(0, 8));
                        onClose();
                      }}
                    >
                      <Sparkles size={13} style={{ color: "var(--coral)" }} />
                      {connected
                        ? "Ask Samantha AI to quiz me aloud on these flashcards"
                        : "Start voice quiz with Samantha AI on these flashcards"}
                    </button>
                  )}
                </div>
              ) : (
                visibleVocab.map((v) => {
                  const isOpen = !!revealed[v.id];
                  return (
                    <div key={v.id} className={`ledger-card ${v.due ? "ledger-card-due" : ""}`}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                        <div
                          style={{ flex: 1, cursor: "pointer" }}
                          onClick={() => setRevealed((r) => ({ ...r, [v.id]: !r[v.id] }))}
                        >
                          <div style={{ display: "flex", alignItems: "baseline", gap: 8, flexWrap: "wrap" }}>
                            <span style={{ fontSize: 19, fontWeight: 500 }}>{v.term}</span>
                            {v.part_of_speech && <span className="dict-pos">{v.part_of_speech}</span>}
                          </div>
                          {v.lemma && v.lemma.toLowerCase() !== v.term.toLowerCase() && (
                            <div style={{ fontSize: 12.5, color: "var(--ink-dim)", marginTop: 1 }}>{v.lemma}</div>
                          )}
                          {v.reading && (
                            <div style={{ fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--coral)", marginTop: 2 }}>
                              {v.reading}
                            </div>
                          )}
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                          <span
                            style={{
                              fontFamily: "var(--font-mono)",
                              fontSize: 11,
                              color: v.due ? "var(--mustard)" : "var(--sage)",
                            }}
                          >
                            {v.due ? "DUE" : `${Math.max(1, Math.round(v.interval_days))}d`}
                          </span>
                          <button className="close-x" onClick={() => void onDeleteVocab(v.id)} aria-label="Delete word">
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </div>

                      {!isOpen ? (
                        <button
                          className="paper-btn"
                          style={{ marginTop: 10 }}
                          onClick={() => setRevealed((r) => ({ ...r, [v.id]: true }))}
                        >
                          Reveal meaning
                        </button>
                      ) : (
                        <div style={{ marginTop: 10 }}>
                          <div style={{ fontSize: 15.5, fontWeight: 500, color: "var(--ink)" }}>{v.translation}</div>
                          {v.definition && (
                            <div style={{ fontSize: 13.5, color: "var(--ink-dim)", marginTop: 4, lineHeight: 1.45 }}>
                              {v.definition}
                            </div>
                          )}
                          {v.example && (
                            <div
                              style={{
                                marginTop: 8,
                                paddingLeft: 10,
                                borderLeft: "2.5px solid var(--coral)",
                                fontSize: 13,
                                color: "var(--ink)",
                              }}
                            >
                              <div>{v.example}</div>
                              {v.context_translation && (
                                <div style={{ color: "var(--ink-dim)", fontStyle: "italic", marginTop: 2 }}>
                                  {v.context_translation}
                                </div>
                              )}
                            </div>
                          )}
                          <div className="srs-row">
                            <button
                              className="srs-btn"
                              onClick={async () => {
                                await onReviewVocab(v.id, "again");
                                setRevealed((r) => ({ ...r, [v.id]: false }));
                              }}
                            >
                              Again
                            </button>
                            <button
                              className="srs-btn"
                              onClick={async () => {
                                await onReviewVocab(v.id, "hard");
                                setRevealed((r) => ({ ...r, [v.id]: false }));
                              }}
                            >
                              Hard
                            </button>
                            <button
                              className="srs-btn good"
                              onClick={async () => {
                                await onReviewVocab(v.id, "good");
                                setRevealed((r) => ({ ...r, [v.id]: false }));
                              }}
                            >
                              Good
                            </button>
                            <button
                              className="srs-btn"
                              onClick={async () => {
                                await onReviewVocab(v.id, "easy");
                                setRevealed((r) => ({ ...r, [v.id]: false }));
                              }}
                            >
                              Easy
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          )}

          {tab === "corrections" && (
            <div>
              {corrections.length === 0 ? (
                <div className="empty-state">
                  No phrasing or pronunciation upgrades logged yet.<br />
                  Samantha AI quietly logs gentle upgrades here as you speak.
                </div>
              ) : (
                corrections.map((c) => (
                  <div key={c.id} className="ledger-card">
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-dim)", textTransform: "uppercase" }}>
                        {c.category}
                      </span>
                      <button className="close-x" onClick={() => void onDeleteCorrection(c.id)} aria-label="Delete correction">
                        <Trash2 size={14} />
                      </button>
                    </div>
                    <div className="diff-spoken">{c.spoken}</div>
                    <div className="diff-natural" style={{ fontSize: 17, marginTop: 4 }}>
                      {c.natural}
                    </div>
                    {c.explanation && (
                      <p style={{ margin: "8px 0 0", fontSize: 13, color: "var(--ink-dim)", lineHeight: 1.45 }}>
                        {c.explanation}
                      </p>
                    )}
                  </div>
                ))
              )}
            </div>
          )}

          {tab === "memories" && (
            <div>
              <form
                style={{ display: "flex", gap: 8, marginBottom: 14 }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!newMem.trim()) return;
                  await onAddMemory(newMem.trim());
                  setNewMem("");
                }}
              >
                <input
                  className="field-input"
                  value={newMem}
                  onChange={(e) => setNewMem(e.target.value)}
                  placeholder="Add something Samantha AI should remember..."
                />
                <button type="submit" className="paper-btn primary">
                  Remember
                </button>
              </form>

              {memories.length === 0 ? (
                <div className="empty-state">
                  No saved memories yet. Samantha AI remembers your goals and interests across chats — and you can forget
                  any item permanently here.
                </div>
              ) : (
                memories.map((m) => (
                  <div
                    key={m.id}
                    className="ledger-card"
                    style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}
                  >
                    <div>
                      <div style={{ fontSize: 14.5 }}>{m.fact}</div>
                      <div style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-dim)", marginTop: 4 }}>
                        {m.category}
                      </div>
                    </div>
                    <button className="paper-btn danger" onClick={() => void onDeleteMemory(m.id)}>
                      Forget
                    </button>
                  </div>
                ))
              )}
            </div>
          )}

          {tab === "sessions" && (
            <div>
              {sessions.length === 0 ? (
                <div className="empty-state">Your finished conversations and transcripts will appear here.</div>
              ) : (
                sessions.map((s) => (
                  <details key={s.id} className="ledger-card">
                    <summary style={{ cursor: "pointer", listStyle: "none" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <strong style={{ fontWeight: 500 }}>{s.scenario_title}</strong>
                        <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-dim)" }}>
                          {s.language.toUpperCase()} · {s.turns_count} turns · {s.duration_s}s
                        </span>
                      </div>
                      <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--ink-dim)" }}>{s.summary}</p>
                    </summary>
                    <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--ink-faint)", display: "flex", flexDirection: "column", gap: 8 }}>
                      {s.transcript.map((turn, idx) => (
                        <div key={idx} style={{ fontSize: 13.5, lineHeight: 1.45 }}>
                          <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: turn.role === "tutor" ? "var(--coral)" : "var(--ink-dim)", marginRight: 8 }}>
                            {turn.role === "tutor" ? "SAMANTHA" : "YOU"}
                          </span>
                          {turn.text}
                        </div>
                      ))}
                    </div>
                  </details>
                ))
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
