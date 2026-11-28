import { BookOpen, Check, Languages, Layers, Loader2, Volume2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { DictionaryEntry, LanguageItem } from "../types";

interface Props {
  word: string;
  context: string;
  targetLanguage: LanguageItem;
  baseLanguage: LanguageItem;
  connected: boolean;
  alreadySaved?: boolean;
  onSaveCard: (entry: DictionaryEntry) => Promise<void>;
  onHearWord: (word: string) => void;
  onOpenFlashcards: () => void;
  onClose: () => void;
}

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

function speakWordLocally(word: string, langCode: string) {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const utter = new SpeechSynthesisUtterance(word);
  utter.lang = BCP47_MAP[langCode] ?? langCode;
  utter.rate = 0.85;
  window.speechSynthesis.speak(utter);
}

const lookupCache = new Map<string, DictionaryEntry>();

function highlightWordInContext(context: string, word: string) {
  if (!context || !word) return context;
  const escaped = word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = context.split(new RegExp(`(${escaped})`, "gi"));
  return parts.map((part, idx) =>
    part.toLowerCase() === word.toLowerCase() ? (
      <mark key={idx} className="dict-ctx-hit">
        {part}
      </mark>
    ) : (
      <span key={idx}>{part}</span>
    ),
  );
}

export function WordLookupModal({
  word,
  context,
  targetLanguage,
  baseLanguage,
  connected,
  alreadySaved = false,
  onSaveCard,
  onHearWord,
  onOpenFlashcards,
  onClose,
}: Props) {
  const cacheKey = `${targetLanguage.code}:${baseLanguage.code}:${word.toLowerCase()}:${context.slice(0, 140)}`;
  const [entry, setEntry] = useState<DictionaryEntry | null>(() => lookupCache.get(cacheKey) ?? null);
  const [loading, setLoading] = useState(!lookupCache.has(cacheKey));
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(alreadySaved);
  const [showCtxTrans, setShowCtxTrans] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    const cached = lookupCache.get(cacheKey);
    if (cached) {
      setEntry(cached);
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setErr(null);
    void api
      .dictionaryLookup({
        word,
        context,
        target_language: targetLanguage.name,
        base_language: baseLanguage.name,
      })
      .then((res) => {
        if (cancelled) return;
        lookupCache.set(cacheKey, res);
        setEntry(res);
      })
      .catch((ex: unknown) => {
        if (!cancelled) {
          setErr(ex instanceof Error ? ex.message : "Could not load dictionary entry.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [cacheKey, word, context, targetLanguage.name, baseLanguage.name]);

  const handleSave = async () => {
    if (saving) return;
    setSaving(true);
    try {
      const payload: DictionaryEntry = entry ?? {
        word,
        lemma: word,
        part_of_speech: "",
        grammar_note: "",
        pronunciation: "",
        translation: word,
        definition: "",
        context,
        context_translation: "",
      };
      await onSaveCard(payload);
      setSaved(true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="dict-backdrop" onClick={onClose} role="dialog" aria-modal="true" aria-label={`Dictionary: ${word}`}>
      <div className="dict-modal" onClick={(e) => e.stopPropagation()}>
        <button className="dict-close" onClick={onClose} aria-label="Close dictionary card">
          <X size={18} />
        </button>

        {/* Big Centered Editorial Word */}
        <h2 className="dict-word">{word}</h2>

        {/* Lemma, Part of Speech, IPA Pronunciation & Always-Available Listen button */}
        <div className="dict-meta-row">
          {entry?.lemma && entry.lemma.toLowerCase() !== word.toLowerCase() && (
            <span className="dict-lemma">{entry.lemma}</span>
          )}
          {entry?.part_of_speech && <span className="dict-pos">{entry.part_of_speech}</span>}
          {entry?.pronunciation && (
            <span className="dict-pron" title="IPA pronunciation">
              {entry.pronunciation}
            </span>
          )}
          <button
            type="button"
            className="dict-hear-btn"
            onClick={() => {
              if (connected) {
                onHearWord(word);
              } else {
                speakWordLocally(word, targetLanguage.code);
              }
            }}
            title={`Listen to "${word}"`}
          >
            <Volume2 size={12} /> Listen
          </button>
        </div>

        {/* Dictionary Meaning Section */}
        <div className="dict-section">
          <div className="dict-eyebrow">
            <BookOpen size={11} /> DICTIONARY MEANING · {baseLanguage.code.toUpperCase()}
          </div>
          {loading ? (
            <div className="dict-loading">
              <Loader2 size={14} className="spin" /> Looking up dictionary meaning &amp; context…
            </div>
          ) : err ? (
            <p className="dict-error">{err}</p>
          ) : entry ? (
            <>
              <div className="dict-translation">{entry.translation}</div>
              {entry.definition && <p className="dict-definition">{entry.definition}</p>}
              {entry.grammar_note && <div className="dict-grammar">{entry.grammar_note}</div>}
            </>
          ) : null}
        </div>

        {/* Context Sentence + Optional [文A EN] Pill */}
        {context && (
          <div className="dict-section">
            <div className="dict-eyebrow">CONTEXT</div>
            <p className="dict-context-target">
              {highlightWordInContext(context, word)}
              {entry?.context_translation && (
                <button
                  type="button"
                  className={`inline-trans-btn ${showCtxTrans ? "active" : ""}`}
                  onClick={() => setShowCtxTrans((v) => !v)}
                  title={
                    showCtxTrans
                      ? `Hide ${baseLanguage.name} context translation`
                      : `Translate context sentence to ${baseLanguage.name}`
                  }
                >
                  <Languages size={10} />
                  <span>{baseLanguage.code.toUpperCase()}</span>
                </button>
              )}
            </p>
            {showCtxTrans && entry?.context_translation && (
              <div className="inline-translation" style={{ marginTop: 8 }}>
                <span>{entry.context_translation}</span>
              </div>
            )}
          </div>
        )}

        {/* Primary CTA */}
        <div className="dict-actions">
          <button
            type="button"
            className={`dict-save-btn ${saved ? "saved" : ""}`}
            disabled={saving || loading}
            onClick={() => void handleSave()}
          >
            {saved ? (
              <>
                <Check size={15} /> Saved to Vocabulary &amp; Flashcards
              </>
            ) : saving ? (
              <>
                <Loader2 size={15} className="spin" /> Saving flashcard…
              </>
            ) : (
              <>
                <Layers size={15} /> Save to Flashcards
              </>
            )}
          </button>

          {saved ? (
            <button
              type="button"
              className="dict-link-btn"
              onClick={() => {
                onClose();
                onOpenFlashcards();
              }}
            >
              Study your flashcards now →
            </button>
          ) : (
            <p className="dict-footnote">
              Saves word, dictionary meaning, pronunciation &amp; context automatically into your spaced-repetition deck.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
