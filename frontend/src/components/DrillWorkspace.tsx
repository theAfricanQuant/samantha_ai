import {
  ArrowLeft,
  ArrowRight,
  BookmarkPlus,
  BookOpen,
  Check,
  ExternalLink,
  Eye,
  EyeOff,
  FileText,
  Languages,
  Layers,
  Lightbulb,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  RotateCcw,
  Sparkles,
  Upload,
  Volume2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import type {
  ActiveSurface,
  DictionaryEntry,
  DrillMode,
  DrillModeItem,
  DrillPromptData,
  InstructionMode,
  LanguageItem,
  MaterialItem,
  ReviewRating,
  StrictnessLevel,
  VocabItem,
  WorkspaceStage,
} from "../types";
import { FlashcardsStage } from "./FlashcardsStage";
import { WordLookupModal } from "./WordLookupModal";

interface Props {
  material: MaterialItem | null;
  targetLanguage: LanguageItem;
  baseLanguage: LanguageItem;
  drillModes: DrillModeItem[];
  activeDrillMode: DrillMode;
  activeStage: WorkspaceStage;
  samanthaVisible: boolean;
  onToggleSamanthaPane: () => void;
  instructionMode: InstructionMode;
  strictness: StrictnessLevel;
  chunkedDrills: boolean;
  surface: ActiveSurface | null;
  tutorCaption: string;
  connected: boolean;
  showTranslation: boolean;
  repeatMispronounced: boolean;
  vocab: VocabItem[];
  dueCount: number;
  onSelectStage: (stage: WorkspaceStage) => void;
  onToggleTranslation: () => void;
  onToggleRepeatMispronounced: () => Promise<void>;
  onToggleChunkedDrills: () => Promise<void>;
  onSelectDrillMode: (mode: DrillMode) => Promise<void>;
  onSelectInstructionMode: (mode: InstructionMode) => Promise<void>;
  onSelectStrictness: (strictness: StrictnessLevel) => Promise<void>;
  onOpenMaterials: () => void;
  onOpenNotebook: () => void;
  onDismissSurface: () => void;
  onSayToSamantha: (prompt: string) => void;
  onSavePhrase: (phrase: string, translation: string, reading?: string) => Promise<void>;
  onSaveWordCard: (entry: DictionaryEntry) => Promise<void>;
  onReviewVocab: (id: string, rating: ReviewRating) => Promise<void>;
  onAddVocab: (term: string, translation: string, reading: string) => Promise<void>;
  onDeleteVocab: (id: string) => Promise<void>;
  onQuizFlashcards: (cards: VocabItem[]) => void;
}

function extractYoutubeVideoId(url: string): string | null {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.toLowerCase().replace(/^www\./, "");
    if (host === "youtu.be") {
      const id = parsed.pathname.split("/").filter(Boolean)[0];
      return id && /^[A-Za-z0-9_-]{6,20}$/.test(id) ? id : null;
    }
    if (host === "youtube.com" || host === "m.youtube.com" || host === "music.youtube.com") {
      const v = parsed.searchParams.get("v");
      if (v && /^[A-Za-z0-9_-]{6,20}$/.test(v)) return v;
      const parts = parsed.pathname.split("/").filter(Boolean);
      if ((parts[0] === "shorts" || parts[0] === "embed") && parts[1] && /^[A-Za-z0-9_-]{6,20}$/.test(parts[1])) {
        return parts[1];
      }
    }
  } catch {
    return null;
  }
  return null;
}

function extractYoutubeStartSeconds(url: string): number {
  try {
    const parsed = new URL(url);
    const raw = (parsed.searchParams.get("t") || parsed.searchParams.get("start") || "").trim().toLowerCase();
    if (!raw) return 0;
    if (/^\d+s?$/.test(raw)) return Number.parseInt(raw.replace("s", ""), 10) || 0;
    const m = raw.match(/^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?$/);
    if (m) {
      return (Number(m[1] || 0) * 3600) + (Number(m[2] || 0) * 60) + Number(m[3] || 0);
    }
  } catch {
    return 0;
  }
  return 0;
}

function normalizeMatchText(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s'-]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function matchWords(text: string): string[] {
  return normalizeMatchText(text)
    .split(" ")
    .filter((w) => w.length >= 2 || /^\d+$/.test(w));
}

function wordF1(a: string[], b: string[]): number {
  if (a.length === 0 || b.length === 0) return 0;
  const setB = new Set(b);
  let hits = 0;
  for (const w of a) {
    if (setB.has(w)) hits += 1;
  }
  return (2 * hits) / (a.length + b.length);
}

function wordCoverage(targetWords: string[], haystackSet: Set<string>): number {
  if (targetWords.length === 0) return 0;
  let hits = 0;
  for (const w of targetWords) {
    if (haystackSet.has(w)) hits += 1;
  }
  return hits / targetWords.length;
}

/** Pick the exact or highest-similarity sentence index for a drill_prompt tool call. */
function findBestSentenceIndex(sentences: string[], cue: string, stepHint?: number): number {
  const fallback = Math.min(Math.max(0, (stepHint || 1) - 1), Math.max(0, sentences.length - 1));
  const normCue = normalizeMatchText(cue);
  if (!normCue || sentences.length === 0) return fallback;

  const cueWords = matchWords(cue);

  // 1. Exact normalized match (prefer stepHint if duplicated)
  const exactIndices: number[] = [];
  for (let i = 0; i < sentences.length; i++) {
    if (normalizeMatchText(sentences[i]) === normCue) exactIndices.push(i);
  }
  if (exactIndices.length > 0) {
    if (stepHint && exactIndices.includes(stepHint - 1)) return stepHint - 1;
    return exactIndices[0];
  }

  // 2. Score every sentence by symmetric F1 + containment length ratio (avoids substring false positives)
  let bestIdx = -1;
  let bestScore = 0;
  for (let i = 0; i < sentences.length; i++) {
    const normS = normalizeMatchText(sentences[i]);
    const sWords = matchWords(sentences[i]);
    let score = wordF1(cueWords, sWords);
    if (normS.includes(normCue) || normCue.includes(normS)) {
      const lenRatio = Math.min(normS.length, normCue.length) / Math.max(1, Math.max(normS.length, normCue.length));
      score = Math.max(score, 0.55 + 0.45 * lenRatio);
    }
    // Small tie-breaker toward the explicit stepHint
    if (stepHint && i === stepHint - 1 && score >= 0.45) {
      score += 0.08;
    }
    if (score > bestScore) {
      bestScore = score;
      bestIdx = i;
    }
  }

  return bestIdx >= 0 && bestScore >= 0.5 ? bestIdx : fallback;
}

/** Match Samantha's live spoken caption to the right-pane sentence & phrase so UI never drifts out of sync. */
function syncFromTutorCaption(
  caption: string,
  sentences: string[],
  sentencePhrases: string[][],
  currentIdx: number,
  chunkedDrills: boolean,
): { sentenceIdx: number; phraseIdx: number | null } | null {
  const normCap = normalizeMatchText(caption);
  if (normCap.length < 8 || sentences.length === 0) return null;

  const capWords = matchWords(caption);
  const capWordSet = new Set(capWords);

  let bestSentIdx = -1;
  let bestSentScore = 0;
  let bestFullMatch = false;

  for (let i = 0; i < sentences.length; i++) {
    const normS = normalizeMatchText(sentences[i]);
    const sWords = matchWords(sentences[i]);
    if (sWords.length === 0) continue;

    // Exact containment of full sentence inside Samantha's spoken caption
    const containsFull = normS.length >= 10 && normCap.includes(normS);
    const cov = wordCoverage(sWords, capWordSet);
    let score = 0;
    let isFull = false;

    if (containsFull) {
      // Exact full sentence spoken — prefer longer exact match only when ALL its words are actually spoken
      score = 1.0 + Math.min(0.4, sWords.length * 0.02);
      isFull = true;
    } else if (sWords.length >= 3 && cov >= 0.78) {
      score = cov;
      isFull = cov >= 0.85;
    } else if (chunkedDrills) {
      // Check if Samantha is drilling a specific phrase chunk of this sentence
      const chunks = sentencePhrases[i] ?? [];
      if (chunks.length > 1) {
        for (const ch of chunks) {
          const normCh = normalizeMatchText(ch);
          const chWords = matchWords(ch);
          if (chWords.length < 2) continue;
          const chContains = normCh.length >= 10 && normCap.includes(normCh);
          const chCov = wordCoverage(chWords, capWordSet);
          if (chContains || (chWords.length >= 3 && chCov >= 0.85)) {
            const chScore = (chContains ? 0.82 : chCov * 0.78) + (i === currentIdx ? 0.12 : 0);
            if (chScore > score) {
              score = chScore;
            }
          }
        }
      }
    }

    // Small locality preference for current or immediate next sentence on ties
    if (score > 0 && (i === currentIdx || i === currentIdx + 1)) {
      score += 0.03;
    }

    if (score > bestSentScore) {
      bestSentScore = score;
      bestSentIdx = i;
      bestFullMatch = isFull;
    }
  }

  if (bestSentIdx < 0 || bestSentScore < 0.72) return null;

  const chunks = sentencePhrases[bestSentIdx] ?? [sentences[bestSentIdx]];
  if (!chunkedDrills || chunks.length <= 1) {
    return { sentenceIdx: bestSentIdx, phraseIdx: 0 };
  }

  // Determine whether Samantha is on Ganzer Satz (0) or a specific Teil (1..N)
  const fullCueRegex =
    /\b(komplette[n]?\s+satz|ganze[n]?\s+satz|alles\s+zusammen|full\s+sentence|whole\s+sentence|entire\s+sentence)\b/;
  if (fullCueRegex.test(normCap) || bestFullMatch) {
    return { sentenceIdx: bestSentIdx, phraseIdx: 0 };
  }

  const explicitPart = normCap.match(/\b(?:teil|part)\s+(\d+)\b/);
  if (explicitPart) {
    const n = Number(explicitPart[1]);
    if (n >= 1 && n <= chunks.length) {
      return { sentenceIdx: bestSentIdx, phraseIdx: n };
    }
  }
  const ordinalMap: Array<[RegExp, number]> = [
    [/\b(erste[n]?\s+teil|first\s+part)\b/, 1],
    [/\b(zweite[n]?\s+teil|second\s+part)\b/, 2],
    [/\b(dritte[n]?\s+teil|third\s+part)\b/, 3],
    [/\b(vierte[n]?\s+teil|fourth\s+part)\b/, 4],
  ];
  for (const [rx, num] of ordinalMap) {
    if (rx.test(normCap) && num <= chunks.length) {
      return { sentenceIdx: bestSentIdx, phraseIdx: num };
    }
  }

  // Match the specific chunk spoken inside caption
  let bestChunkIdx = -1;
  let bestChunkScore = 0;
  for (let p = 0; p < chunks.length; p++) {
    const chWords = matchWords(chunks[p]);
    if (chWords.length === 0) continue;
    const cov = wordCoverage(chWords, capWordSet);
    if (cov >= 0.75 && cov > bestChunkScore) {
      bestChunkScore = cov;
      bestChunkIdx = p + 1;
    }
  }

  return {
    sentenceIdx: bestSentIdx,
    phraseIdx: bestChunkIdx > 0 ? bestChunkIdx : null,
  };
}

/** Extract clean matchable term stems (stripping leading articles like 'der/die/das/le/la/el'). */
function buildHighlightSet(terms: string[]): Set<string> {
  const out = new Set<string>();
  const articlePrefix = /^(?:der|die|das|den|dem|des|ein|eine|einen|einem|einer|le|la|les|un|une|el|los|las|il|lo|gli)\s+/i;
  for (const raw of terms) {
    const cleaned = raw.trim().replace(articlePrefix, "").trim();
    if (cleaned.length >= 3) {
      out.add(cleaned.toLowerCase());
    }
  }
  return out;
}

/** Render text where EVERY word is gently tappable for Dictionary + Save-to-Flashcard lookup,
 *  and key/focus terms carry a warm dotted coral underline. */
function renderAnnotatedText(
  text: string,
  termSet: Set<string>,
  onLookupWord: (word: string) => void,
) {
  if (!text) return text;
  // Split preserving words vs punctuation/whitespace
  const tokens = text.split(/([\p{L}\p{N}ÄÖÜäöüß'-]+)/u);
  return tokens.map((tok, i) => {
    const cleanWord = tok.replace(/^['-]+|['-]+$/g, "");
    const low = cleanWord.toLowerCase();
    const isWord = cleanWord.length >= 2 && /\p{L}/u.test(cleanWord);
    if (!isWord) {
      return <span key={i}>{tok}</span>;
    }
    const isKey =
      termSet.size > 0 &&
      low.length >= 3 &&
      (termSet.has(low) || (low.length >= 5 && termSet.has(low.slice(0, -1))));
    return (
      <span
        key={i}
        role="button"
        tabIndex={0}
        className={isKey ? "inline-term" : "prose-word"}
        title={`Click "${cleanWord}" for dictionary meaning & Save to Flashcards`}
        onClick={(e) => {
          e.stopPropagation();
          onLookupWord(cleanWord);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            e.stopPropagation();
            onLookupWord(cleanWord);
          }
        }}
      >
        {tok}
      </span>
    );
  });
}

export function DrillWorkspace({
  material,
  targetLanguage,
  baseLanguage,
  drillModes,
  activeDrillMode,
  activeStage,
  samanthaVisible,
  onToggleSamanthaPane,
  instructionMode,
  strictness,
  chunkedDrills,
  surface,
  tutorCaption,
  connected,
  showTranslation,
  repeatMispronounced,
  vocab,
  dueCount,
  onSelectStage,
  onToggleTranslation,
  onToggleRepeatMispronounced,
  onToggleChunkedDrills,
  onSelectDrillMode,
  onSelectInstructionMode,
  onSelectStrictness,
  onOpenMaterials,
  onOpenNotebook,
  onDismissSurface,
  onSayToSamantha,
  onSavePhrase,
  onSaveWordCard,
  onReviewVocab,
  onAddVocab,
  onDeleteVocab,
  onQuizFlashcards,
}: Props) {
  const isGermanTarget = targetLanguage.code === "de";
  const targetTag = targetLanguage.code.toUpperCase();
  const baseTag = baseLanguage.code.toUpperCase();
  const partWord = isGermanTarget ? "Teil" : "Part";
  const fullSentenceLabel = isGermanTarget ? "Ganzer Satz" : "Full sentence";
  const sentences = material?.sentences ?? [];
  const sentencePhrases = material?.sentence_phrases ?? [];
  const concepts = material?.concepts ?? [];
  const exercises = material?.exercises ?? [];
  const advancedDrillModes = useMemo(
    () => drillModes.filter((d) => d.id !== "teach_lesson" && d.id !== "shadow_repeat"),
    [drillModes],
  );
  const [revealedExercises, setRevealedExercises] = useState<Record<number, boolean>>({});
  const [activeConceptIdx, setActiveConceptIdx] = useState<number | null>(null);
  const [teachCueLine, setTeachCueLine] = useState<string>("");
  const [selectedIdx, setSelectedIdx] = useState(0);
  // 1-indexed phrase chunk inside selectedIdx; 0 = Ganzer Satz (full sentence)
  const [activePhraseIdx, setActivePhraseIdx] = useState(1);
  // Persist last drill prompt so corrections / word-retry cards never wipe active drill metadata
  const [lastDrill, setLastDrill] = useState<DrillPromptData | null>(null);
  const [translations, setTranslations] = useState<Record<string, string>>({});
  const [translatingKeys, setTranslatingKeys] = useState<Record<string, boolean>>({});
  // Per-row inline 文A translation overrides (independent of global showTranslation)
  const [rowTransOverride, setRowTransOverride] = useState<Record<number, boolean>>({});
  // Per-line inline 文A toggles for Concept examples, Drills, Natural Upgrades, and Try-Saying strip
  const [extraTransOpen, setExtraTransOpen] = useState<Record<string, boolean>>({});
  const [savedKeys, setSavedKeys] = useState<Record<string, boolean>>({});
  const [lookupWord, setLookupWord] = useState<{ word: string; context: string } | null>(null);
  const [showVideoPlayer, setShowVideoPlayer] = useState(false);
  const itemRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const conceptRefs = useRef<Record<number, HTMLElement | null>>({});
  const lastMaterialIdRef = useRef<string | undefined>(undefined);
  const manualJumpLockUntilRef = useRef<number>(0);

  const sourceUrl = useMemo(() => {
    const ref = (material?.source_ref ?? "").trim();
    return /^https?:\/\//i.test(ref) ? ref : null;
  }, [material?.source_ref]);
  const youtubeVideoId = useMemo(
    () => (sourceUrl ? extractYoutubeVideoId(sourceUrl) : null),
    [sourceUrl],
  );
  const youtubeStartSec = useMemo(
    () => (sourceUrl ? extractYoutubeStartSeconds(sourceUrl) : 0),
    [sourceUrl],
  );

  // Reset cursor & per-row toggles ONLY when switching to a genuinely different material ID
  useEffect(() => {
    if (material?.id === lastMaterialIdRef.current) return;
    lastMaterialIdRef.current = material?.id;
    setSelectedIdx(0);
    setActiveConceptIdx(null);
    setTeachCueLine("");
    setLastDrill(null);
    setRowTransOverride({});
    setExtraTransOpen({});
    setRevealedExercises({});
    setShowVideoPlayer(false);
    const firstChunks = material?.sentence_phrases?.[0] ?? [];
    setActivePhraseIdx(chunkedDrills && firstChunks.length > 1 ? 1 : 0);
  }, [material?.id, material?.sentence_phrases, chunkedDrills]);

  // Adjust phrase mode when user toggles Phrases ON/OFF without resetting the sentence index
  useEffect(() => {
    const chunks = material?.sentence_phrases?.[selectedIdx] ?? [];
    setActivePhraseIdx(chunkedDrills && chunks.length > 1 ? 1 : 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chunkedDrills]);

  // Sync highlighted sentence + phrase chunk whenever Samantha sends a new drill_prompt tool call
  // (stays quietly synced without yanking the user off Teach or Flashcards!)
  const incomingDrill = surface?.kind === "drill_prompt" ? surface.data : null;
  useEffect(() => {
    if (!incomingDrill || sentences.length === 0) return;
    setLastDrill(incomingDrill);

    const nextIdx = findBestSentenceIndex(sentences, incomingDrill.german_cue || "", incomingDrill.step);
    setSelectedIdx(nextIdx);

    const chunks = sentencePhrases[nextIdx] ?? [sentences[nextIdx]];
    if (typeof incomingDrill.phrase_index === "number") {
      const clamped =
        incomingDrill.phrase_index <= 0 ? 0 : Math.min(incomingDrill.phrase_index, Math.max(1, chunks.length));
      setActivePhraseIdx(clamped);
    } else if (incomingDrill.active_phrase && chunks.length > 1) {
      const pNorm = normalizeMatchText(incomingDrill.active_phrase);
      const foundP = chunks.findIndex((c) => {
        const cNorm = normalizeMatchText(c);
        return cNorm === pNorm || cNorm.includes(pNorm) || pNorm.includes(cNorm);
      });
      setActivePhraseIdx(foundP >= 0 ? foundP + 1 : 0);
    } else {
      setActivePhraseIdx(chunkedDrills && chunks.length > 1 ? 1 : 0);
    }

    if (incomingDrill.english_translation) {
      const key = sentences[nextIdx] || incomingDrill.german_cue;
      if (key) {
        setTranslations((prev) => ({ ...prev, [key]: incomingDrill.english_translation! }));
      }
    }
    // Only run when a genuinely new drill_prompt object arrives
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [incomingDrill]);

  // Keep Shadow stage highlight locked to what Samantha speaks on the left caption,
  // AND highlight/scroll the active Concept card + surface any quoted sentence while in Teach stage
  useEffect(() => {
    if (!connected || !tutorCaption) return;
    if (Date.now() < manualJumpLockUntilRef.current) return;

    if (activeStage === "teach" && concepts.length > 0) {
      const capWords = matchWords(tutorCaption);
      const capSet = new Set(capWords);
      let bestCIdx = -1;
      let bestCScore = 0;
      concepts.forEach((c, idx) => {
        const blob = `${c.title} ${c.metaphor ?? ""} ${(c.examples ?? []).join(" ")}`;
        const cWords = matchWords(blob).filter((w) => w.length >= 4);
        if (cWords.length === 0) return;
        const hits = cWords.filter((w) => capSet.has(w)).length;
        const score = hits / Math.min(cWords.length, 10);
        if (hits >= 2 && score > bestCScore) {
          bestCScore = score;
          bestCIdx = idx;
        }
      });
      if (bestCIdx >= 0 && bestCIdx !== activeConceptIdx) {
        setActiveConceptIdx(bestCIdx);
      }
    }

    if (sentences.length === 0) return;
    const synced = syncFromTutorCaption(tutorCaption, sentences, sentencePhrases, selectedIdx, chunkedDrills);
    if (!synced) return;

    if (activeStage === "teach") {
      const matchedLine = sentences[synced.sentenceIdx];
      if (matchedLine) setTeachCueLine(matchedLine);
      return;
    }
    if (activeStage !== "shadow") return;

    if (synced.sentenceIdx !== selectedIdx) {
      setSelectedIdx(synced.sentenceIdx);
      const nextChunks = sentencePhrases[synced.sentenceIdx] ?? [sentences[synced.sentenceIdx]];
      if (synced.phraseIdx !== null) {
        setActivePhraseIdx(synced.phraseIdx);
      } else {
        setActivePhraseIdx(chunkedDrills && nextChunks.length > 1 ? 1 : 0);
      }
    } else if (synced.phraseIdx !== null && synced.phraseIdx !== activePhraseIdx) {
      setActivePhraseIdx(synced.phraseIdx);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tutorCaption, connected, sentences, concepts, chunkedDrills, activeStage]);

  const drillData = lastDrill;

  // Scroll active sentence or active concept smoothly into view
  useEffect(() => {
    if (activeStage === "shadow") {
      itemRefs.current[selectedIdx]?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    } else if (activeStage === "teach" && activeConceptIdx !== null) {
      conceptRefs.current[activeConceptIdx]?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [selectedIdx, activeConceptIdx, activeStage]);

  const activeSentence = sentences[selectedIdx] ?? drillData?.german_cue ?? "";
  const activeChunks = sentencePhrases[selectedIdx] ?? (activeSentence ? [activeSentence] : []);
  const showPhraseBreaks = chunkedDrills && activeChunks.length > 1;
  const focusedGermanText =
    showPhraseBreaks && activePhraseIdx > 0 && activePhraseIdx <= activeChunks.length
      ? activeChunks[activePhraseIdx - 1]
      : activeSentence;

  const highlightTermSet = useMemo(
    () => buildHighlightSet([...(drillData?.focus_words ?? []), ...(material?.key_terms ?? [])]),
    [drillData?.focus_words, material?.key_terms],
  );

  const savedTermSet = useMemo(() => new Set(vocab.map((v) => v.term.toLowerCase())), [vocab]);

  const openWordLookup = (word: string, context: string) => {
    setLookupWord({ word, context });
  };

  const requestTranslation = (text: string) => {
    const key = `${baseLanguage.code}:${text}`;
    if (!text || translations[key] || translatingKeys[key]) return;
    setTranslatingKeys((prev) => ({ ...prev, [key]: true }));
    void api
      .translate(text, baseLanguage.name)
      .then((res) => {
        if (res.translation) {
          setTranslations((prev) => ({ ...prev, [key]: res.translation }));
        }
      })
      .catch(() => {
        setTranslations((prev) => ({ ...prev, [key]: "Could not load translation." }));
      })
      .finally(() => {
        setTranslatingKeys((prev) => {
          const next = { ...prev };
          delete next[key];
          return next;
        });
      });
  };

  // Auto-translate the active sentence/phrase (or any individually opened rows) whenever visible
  useEffect(() => {
    sentences.forEach((sent, idx) => {
      const isRowOpen = rowTransOverride[idx] ?? showTranslation;
      if (!isRowOpen) return;
      const isAct = idx === selectedIdx;
      const rowChunks = sentencePhrases[idx] ?? [sent];
      const useChunks = isAct && chunkedDrills && rowChunks.length > 1;
      const targetText = useChunks && activePhraseIdx > 0 ? (rowChunks[activePhraseIdx - 1] ?? sent) : sent;
      const key = `${baseLanguage.code}:${targetText}`;
      if (!translations[key] && !translatingKeys[key]) {
        requestTranslation(targetText);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showTranslation, rowTransOverride, selectedIdx, activePhraseIdx, chunkedDrills, baseLanguage.code, sentences]);

  const anyRowOpen = showTranslation || Object.values(rowTransOverride).some(Boolean);

  const jumpToSentence = (idx: number) => {
    if (idx < 0 || idx >= sentences.length) return;
    manualJumpLockUntilRef.current = Date.now() + 2200;
    setSelectedIdx(idx);
    const chunks = sentencePhrases[idx] ?? [sentences[idx]];
    const startPhrase = chunkedDrills && chunks.length > 1 ? 1 : 0;
    setActivePhraseIdx(startPhrase);
    if (connected) {
      const target = startPhrase > 0 ? chunks[0] : sentences[idx];
      onSayToSamantha(
        startPhrase > 0
          ? `Let's jump to sentence ${idx + 1} of ${sentences.length}, Part 1 of ${chunks.length}: "${target}" (full sentence: "${sentences[idx]}"). Drill Part 1 first.`
          : `Let's jump to sentence ${idx + 1} of ${sentences.length} and drill: "${sentences[idx]}"`,
      );
    }
  };

  const jumpToPhrase = (phraseIdx: number) => {
    manualJumpLockUntilRef.current = Date.now() + 2200;
    setActivePhraseIdx(phraseIdx);
    if (!connected) return;
    if (phraseIdx === 0) {
      onSayToSamantha(
        `Let's put the whole sentence ${selectedIdx + 1} together in one go now: "${activeSentence}"`,
      );
    } else {
      const phrase = activeChunks[phraseIdx - 1];
      if (phrase) {
        onSayToSamantha(
          `Let's drill sentence ${selectedIdx + 1}, Part ${phraseIdx} of ${activeChunks.length}: "${phrase}". Speak only this short phrase and wait for me to repeat it.`,
        );
      }
    }
  };

  const handleSaveActive = async () => {
    if (!activeSentence) return;
    const key = `${baseLanguage.code}:${activeSentence}`;
    let tr = translations[key];
    if (!tr) {
      try {
        const res = await api.translate(activeSentence, baseLanguage.name);
        tr = res.translation;
        setTranslations((prev) => ({ ...prev, [key]: tr }));
      } catch {
        tr = material?.title ?? `Saved ${targetLanguage.name} sentence`;
      }
    }
    await onSavePhrase(activeSentence, tr);
    setSavedKeys((prev) => ({ ...prev, [activeSentence]: true }));
  };

  const renderLineTransPill = (lineKey: string, text: string) => {
    const open = !!extraTransOpen[lineKey];
    return (
      <button
        type="button"
        className={`inline-trans-btn ${open ? "active" : ""}`}
        aria-label={open ? `Hide ${baseLanguage.name} translation` : `Translate to ${baseLanguage.name}`}
        title={open ? `Hide ${baseLanguage.name} translation` : `Translate this line to ${baseLanguage.name}`}
        onClick={(e) => {
          e.stopPropagation();
          const next = !open;
          setExtraTransOpen((prev) => ({ ...prev, [lineKey]: next }));
          if (next) requestTranslation(text);
        }}
      >
        <Languages size={10} />
        <span>{baseTag}</span>
      </button>
    );
  };

  const renderLineTransBox = (lineKey: string, text: string, fallbackTranslation?: string) => {
    if (!extraTransOpen[lineKey]) return null;
    const key = `${baseLanguage.code}:${text}`;
    const resolved = translations[key] ?? fallbackTranslation;
    const loading = !!translatingKeys[key] && !resolved;
    return (
      <div className="inline-translation" style={{ marginTop: 5 }}>
        <span>{loading ? "Translating…" : (resolved ?? "")}</span>
      </div>
    );
  };

  const secondarySurface = surface && surface.kind !== "drill_prompt" ? surface : null;

  return (
    <aside className="split-right" aria-label={`${targetLanguage.name} drill workspace`}>
      {/* Workspace Header */}
      <div className="ws-header">
        <div className="ws-title-row">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 4, flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              {!samanthaVisible && (
                <button
                  type="button"
                  className="paper-btn primary"
                  style={{ padding: "4px 11px", fontSize: 12 }}
                  onClick={onToggleSamanthaPane}
                  title="Bring Samantha AI's voice panel back"
                >
                  <PanelLeftOpen size={13} />
                  <span>Show Samantha AI</span>
                  {connected && (
                    <span
                      style={{
                        width: 7,
                        height: 7,
                        borderRadius: "50%",
                        background: "#a8f0c0",
                        display: "inline-block",
                      }}
                    />
                  )}
                </button>
              )}
              <div className="ws-eyebrow" style={{ marginBottom: 0 }}>
                ACTIVE {targetLanguage.name.toUpperCase()} MATERIAL
              </div>
              {material?.cefr_level && (
                <span
                  className="focus-badge"
                  title={`Content level graded as CEFR ${material.cefr_level}`}
                  style={{ fontSize: 10.5, padding: "1px 8px" }}
                >
                  {material.cefr_level}
                </span>
              )}
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
              {youtubeVideoId && (
                <button
                  type="button"
                  className={`paper-btn ${showVideoPlayer ? "primary" : ""}`}
                  onClick={() => setShowVideoPlayer((v) => !v)}
                  style={{ padding: "5px 10px", fontSize: 12 }}
                  title={showVideoPlayer ? "Hide embedded YouTube player" : "Play original YouTube video right here"}
                >
                  <Play size={12} /> {showVideoPlayer ? "Hide video" : "Watch video"}
                </button>
              )}
              {sourceUrl && (
                <a
                  href={sourceUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="paper-btn"
                  style={{ padding: "5px 9px", fontSize: 12, textDecoration: "none" }}
                  title={youtubeVideoId ? "Open original video on YouTube in a new tab" : "Open original webpage in a new tab"}
                >
                  <ExternalLink size={12} /> {youtubeVideoId ? "YouTube" : "Source"}
                </a>
              )}
              {samanthaVisible && (
                <button
                  type="button"
                  className="paper-btn"
                  onClick={onToggleSamanthaPane}
                  style={{ padding: "5px 10px", fontSize: 12 }}
                  title="Hide Samantha AI pane to study full-width"
                >
                  <PanelLeftClose size={13} /> Hide Samantha AI
                </button>
              )}
              <button className="paper-btn" onClick={onOpenMaterials} style={{ padding: "5px 11px", fontSize: 12.5 }}>
                <Upload size={13} /> Load / Switch
              </button>
            </div>
          </div>
          <h2 className="ws-title">{material ? material.title : "No material loaded"}</h2>
        </div>

        {/* Collapsible Original YouTube Video Player (toggled via "Watch video") */}
        {youtubeVideoId && showVideoPlayer && (
          <div
            style={{
              marginTop: 10,
              marginBottom: 4,
              borderRadius: 12,
              overflow: "hidden",
              border: "1px solid var(--paper-line)",
              background: "#161413",
            }}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                padding: "6px 10px",
                background: "var(--paper-soft)",
                borderBottom: "1px solid var(--paper-line)",
                fontSize: 11.5,
                color: "var(--ink-dim)",
              }}
            >
              <span>Original YouTube video — compare directly alongside Samantha AI</span>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                {sourceUrl && (
                  <a
                    href={sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    style={{
                      color: "var(--coral)",
                      textDecoration: "none",
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 4,
                      fontWeight: 500,
                    }}
                  >
                    Open on YouTube <ExternalLink size={11} />
                  </a>
                )}
                <button
                  type="button"
                  className="close-x"
                  style={{ width: 22, height: 22 }}
                  onClick={() => setShowVideoPlayer(false)}
                  aria-label="Hide video"
                >
                  <X size={13} />
                </button>
              </div>
            </div>
            <div style={{ position: "relative", width: "100%", maxWidth: 520, margin: "0 auto", aspectRatio: "16 / 9" }}>
              <iframe
                src={`https://www.youtube-nocookie.com/embed/${youtubeVideoId}?rel=0${youtubeStartSec > 0 ? `&start=${youtubeStartSec}` : ""}`}
                title={material?.title ?? "Original YouTube video"}
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                allowFullScreen
                style={{ width: "100%", height: "100%", border: 0, display: "block" }}
              />
            </div>
          </div>
        )}

        {/* 4-Stage Navigation Bar (Teach Default · Shadow · Drills · Flashcards) */}
        <div className="ws-section-tabs" role="tablist" aria-label="Learning stages">
          <button
            type="button"
            role="tab"
            aria-selected={activeStage === "teach"}
            className={`ws-sec-tab ${activeStage === "teach" ? "active" : ""}`}
            onClick={() => onSelectStage("teach")}
          >
            <Lightbulb size={13} /> Teach
            {concepts.length > 0 && <span style={{ opacity: 0.72 }}>({concepts.length})</span>}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeStage === "shadow"}
            className={`ws-sec-tab ${activeStage === "shadow" ? "active" : ""}`}
            onClick={() => onSelectStage("shadow")}
          >
            <MessageSquare size={13} /> Shadow
            {sentences.length > 0 && <span style={{ opacity: 0.72 }}>({sentences.length})</span>}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeStage === "drills"}
            className={`ws-sec-tab ${activeStage === "drills" ? "active" : ""}`}
            onClick={() => onSelectStage("drills")}
          >
            <BookOpen size={13} /> Drills
            {exercises.length > 0 && <span style={{ opacity: 0.72 }}>({exercises.length})</span>}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeStage === "flashcards"}
            className={`ws-sec-tab ${activeStage === "flashcards" ? "active" : ""}`}
            onClick={() => onSelectStage("flashcards")}
          >
            <Layers size={13} /> Flashcards
            {vocab.length > 0 && <span style={{ opacity: 0.72 }}>({vocab.length})</span>}
            {dueCount > 0 && (
              <span
                style={{
                  marginLeft: 2,
                  padding: "0 5px",
                  borderRadius: 999,
                  fontSize: 10,
                  fontFamily: "var(--font-mono)",
                  background: activeStage === "flashcards" ? "var(--coral)" : "rgba(205, 79, 51, 0.16)",
                  color: activeStage === "flashcards" ? "var(--paper)" : "var(--coral-deep)",
                }}
              >
                {dueCount}
              </span>
            )}
          </button>
        </div>

        {/* Stage-Specific Controls: Shadowing Toolbar (only shown on Shadow stage) */}
        {activeStage === "shadow" && (
          <div className="ws-controls-row" style={{ marginTop: 10 }}>
            <button
              className={`trans-toggle ${chunkedDrills ? "on" : ""}`}
              onClick={() => void onToggleChunkedDrills()}
              title={
                chunkedDrills
                  ? "Phrase-by-phrase mode is ON — long sentences are drilled in short phrases then assembled"
                  : "Full sentence mode — click to break long sentences into short phrases"
              }
            >
              {chunkedDrills ? "Phrases: ON" : "Phrases: OFF"}
            </button>
            <button
              className={`trans-toggle ${repeatMispronounced ? "on" : ""}`}
              onClick={() => void onToggleRepeatMispronounced()}
              title={
                repeatMispronounced
                  ? "Samantha AI will make you repeat mispronounced words one-by-one before moving on"
                  : "Word retry is OFF — click to make Samantha AI stop and drill mispronounced words"
              }
            >
              <RotateCcw size={12} />
              {repeatMispronounced ? "Repeat: ON" : "Repeat: OFF"}
            </button>
            <button
              className={`trans-toggle ${anyRowOpen ? "on" : ""}`}
              onClick={() => {
                if (anyRowOpen && !showTranslation) {
                  setRowTransOverride({});
                } else {
                  setRowTransOverride({});
                  onToggleTranslation();
                }
              }}
              title={
                anyRowOpen
                  ? `Hide all ${baseLanguage.name} translations`
                  : `Show ${baseLanguage.name} translations on all lines`
              }
            >
              {anyRowOpen ? <EyeOff size={13} /> : <Eye size={13} />}
              {anyRowOpen ? `Hide ${baseTag}` : `All ${baseTag}`}
            </button>
            <select
              className="ws-mode-select"
              aria-label="Pronunciation strictness"
              title={`How strictly Samantha AI checks your ${targetLanguage.name} pronunciation before letting you advance`}
              value={strictness}
              onChange={(e) => void onSelectStrictness(e.target.value as StrictnessLevel)}
            >
              <option value="gentle">Strictness: Gentle</option>
              <option value="balanced">Strictness: Balanced</option>
              <option value="strict">Strictness: Strict</option>
              <option value="native">Strictness: Native</option>
            </select>
            <select
              className="ws-mode-select"
              aria-label="Coaching instruction language"
              title={`Choose how Samantha AI delivers shadowing instructions`}
              value={instructionMode}
              onChange={(e) => void onSelectInstructionMode(e.target.value as InstructionMode)}
            >
              <option value="de_only">Coach: {targetTag} only</option>
              <option value="bilingual_voice">
                Coach: Voice {targetTag} → {baseTag}
              </option>
            </select>
          </div>
        )}

        {/* Stage-Specific Controls: Advanced Drill Mode Selector (only shown on Drills stage) */}
        {activeStage === "drills" && (
          <div className="ws-controls-row" style={{ marginTop: 10 }}>
            <select
              className="ws-mode-select"
              aria-label="Advanced oral drill mode"
              value={
                advancedDrillModes.some((d) => d.id === activeDrillMode)
                  ? activeDrillMode
                  : (advancedDrillModes[0]?.id ?? "grammar_transform")
              }
              onChange={(e) => void onSelectDrillMode(e.target.value as DrillMode)}
            >
              {advancedDrillModes.map((dm) => (
                <option key={dm.id} value={dm.id}>
                  {isGermanTarget ? `${dm.german_title} — ${dm.title}` : dm.title}
                </option>
              ))}
            </select>
            <select
              className="ws-mode-select"
              aria-label="Coaching instruction language"
              value={instructionMode}
              onChange={(e) => void onSelectInstructionMode(e.target.value as InstructionMode)}
            >
              <option value="de_only">Coach: {targetTag} only</option>
              <option value="bilingual_voice">
                Coach: Voice {targetTag} → {baseTag}
              </option>
            </select>
          </div>
        )}
      </div>

      {/* Main Scrollable Workspace Body */}
      <div className="ws-body">
        {activeStage === "flashcards" ? (
          <FlashcardsStage
            vocab={vocab}
            targetLanguage={targetLanguage}
            baseLanguage={baseLanguage}
            connected={connected}
            onReviewVocab={onReviewVocab}
            onAddVocab={onAddVocab}
            onDeleteVocab={onDeleteVocab}
            onAskSamanthaUsage={(card) => {
              const ctxHint = card.example ? ` (seen in: "${card.example}")` : "";
              onSayToSamantha(
                `I'm looking at my flashcard "${card.term}" (${card.translation})${ctxHint}. ` +
                  `Can you explain in friendly ${baseLanguage.name} how native speakers naturally use it, ` +
                  `give me 2 short everyday ${targetLanguage.name} example sentences, and mention any nuance or common mistake?`,
              );
            }}
            onQuizFlashcards={onQuizFlashcards}
            onOpenNotebook={onOpenNotebook}
          />
        ) : !material || (sentences.length === 0 && concepts.length === 0) ? (
          <div className="ws-empty">
            <FileText size={28} style={{ opacity: 0.45, marginBottom: 10 }} />
            <h3 style={{ margin: "0 0 6px", fontWeight: 500, fontSize: 17 }}>
              Drop in any {targetLanguage.name} book, video, or article
            </h3>
            <p style={{ margin: "0 0 18px", color: "var(--ink-dim)", fontSize: 14, lineHeight: 1.55 }}>
              Upload a textbook PDF, YouTube link, transcript, or article. Samantha AI starts in{" "}
              <strong>Guided Teaching</strong> mode by default — switch to <strong>Shadow</strong> or{" "}
              <strong>Flashcards</strong> anytime.
            </p>
            <button className="paper-btn primary" onClick={onOpenMaterials}>
              <Upload size={14} /> Add {targetLanguage.name} Material
            </button>
          </div>
        ) : activeStage === "teach" ? (
          <div className="adaptive-list">
            <div className="adaptive-banner">
              <div>
                <strong>
                  {concepts.length > 0
                    ? `Guided Lesson — Plain ${baseLanguage.name} + Metaphors`
                    : `Guided Walkthrough — ${material.title}`}
                </strong>
                <p>
                  Samantha AI teaches this lesson naturally and occasionally invites you to shadow a key phrase. When you
                  want dedicated sentence-by-sentence pronunciation practice, switch to <em>Shadow</em> anytime.
                </p>
              </div>
              <button
                type="button"
                className="paper-btn primary"
                onClick={() => {
                  if (concepts.length > 0) setActiveConceptIdx(0);
                  onSayToSamantha(
                    concepts.length > 0
                      ? `Walk me through the core ideas of "${material.title}" in very simple ${baseLanguage.name} using vivid everyday metaphors — teach in your own warm words like a friend, check if it makes sense, and occasionally invite me to shadow one short ${targetLanguage.name} phrase aloud.`
                      : `Teach me "${material.title}" naturally in ${baseLanguage.name}: walk through the key ideas, useful ${targetLanguage.name} expressions, and natural phrasing step by step, and once in a while invite me to shadow a short line aloud.`,
                  );
                }}
              >
                <Sparkles size={13} /> {concepts.length > 0 ? "Teach chapter aloud" : "Teach lesson aloud"}
              </button>
            </div>

            {concepts.length > 0 ? (
              concepts.map((c, idx) => {
                const isTeachingThis = activeConceptIdx === idx;
                return (
                  <article
                    key={idx}
                    ref={(el) => {
                      conceptRefs.current[idx] = el;
                    }}
                    className={`concept-card ${isTeachingThis ? "is-teaching" : ""}`}
                  >
                    <div className="concept-head">
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span className="drill-step-num">CONCEPT {idx + 1}</span>
                        {isTeachingThis && <span className="focus-badge">TEACHING NOW</span>}
                      </div>
                      <button
                        type="button"
                        className="paper-btn"
                        style={{ fontSize: 12, padding: "4px 10px" }}
                        onClick={() => {
                          setActiveConceptIdx(idx);
                          onSayToSamantha(
                            `Please teach me the concept "${c.title}" in simple, jargon-free ${baseLanguage.name} with a vivid everyday metaphor in your own words, then give me one tiny ${targetLanguage.name} sentence to try aloud.`,
                          );
                        }}
                      >
                        <Volume2 size={12} /> Teach me this aloud
                      </button>
                    </div>
                    <h3 className="concept-title">{c.title}</h3>
                    <p className="concept-rule">{c.rule_simple}</p>
                    {c.metaphor && (
                      <div className="concept-metaphor">
                        <Lightbulb size={14} style={{ flexShrink: 0, marginTop: 2, color: "var(--coral-deep)" }} />
                        <span>{c.metaphor}</span>
                      </div>
                    )}
                    {c.examples && c.examples.length > 0 && (
                      <div className="concept-examples">
                        {c.examples.map((ex, eIdx) => {
                          const exKey = `concept:${idx}:${eIdx}`;
                          return (
                            <div key={eIdx} className="concept-ex-line">
                              <div>
                                {renderAnnotatedText(ex, highlightTermSet, (w) => openWordLookup(w, ex))}
                                {renderLineTransPill(exKey, ex)}
                              </div>
                              {renderLineTransBox(exKey, ex)}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </article>
                );
              })
            ) : (
              <>
                {material.key_terms.length > 0 && (
                  <article className="concept-card">
                    <div className="concept-head">
                      <span className="drill-step-num">KEY EXPRESSIONS · TAP ANY WORD FOR DICTIONARY &amp; FLASHCARD</span>
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                      {material.key_terms.map((term) => (
                        <button
                          key={term}
                          type="button"
                          className="word-chip clickable"
                          onClick={() => openWordLookup(term, sentences[0] ?? material.content.slice(0, 160))}
                        >
                          {term}
                        </button>
                      ))}
                    </div>
                  </article>
                )}

                <article className="concept-card">
                  <div className="concept-head">
                    <span className="drill-step-num">LESSON PASSAGE ({sentences.length} LINES)</span>
                    <button
                      type="button"
                      className="paper-btn"
                      style={{ fontSize: 12, padding: "4px 10px" }}
                      onClick={() => onSelectStage("shadow")}
                    >
                      <MessageSquare size={12} /> Shadow these lines →
                    </button>
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                    {sentences.map((sent, idx) => {
                      const isRowOpen = rowTransOverride[idx] ?? false;
                      const key = `${baseLanguage.code}:${sent}`;
                      const enText = translations[key] ?? translations[sent];
                      const isTranslating = !!translatingKeys[key];
                      return (
                        <div key={idx} style={{ paddingBottom: 8, borderBottom: "1px solid rgba(51, 35, 25, 0.07)" }}>
                          <div style={{ fontSize: 15.5, lineHeight: 1.5, color: "var(--ink)" }}>
                            {renderAnnotatedText(sent, highlightTermSet, (w) => openWordLookup(w, sent))}
                            <button
                              type="button"
                              className={`inline-trans-btn ${isRowOpen ? "active" : ""}`}
                              onClick={() => {
                                const next = !isRowOpen;
                                setRowTransOverride((prev) => ({ ...prev, [idx]: next }));
                                if (next) requestTranslation(sent);
                              }}
                            >
                              <Languages size={10} />
                              <span>{baseTag}</span>
                            </button>
                          </div>
                          {isRowOpen && (
                            <div className="inline-translation" style={{ marginTop: 6 }}>
                              <span>{isTranslating ? "Translating…" : (enText ?? "")}</span>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </article>
              </>
            )}

            {sentences.length > 0 && (
              <div className="adaptive-banner" style={{ background: "#fffaf4" }}>
                <div>
                  <strong>Ready to practice pronunciation?</strong>
                  <p>
                    Switch to the dedicated <em>Shadow</em> stage — Samantha AI stays connected on the left and shifts
                    straight into phrase-by-phrase shadowing on these {sentences.length} lines.
                  </p>
                </div>
                <button type="button" className="paper-btn primary" onClick={() => onSelectStage("shadow")}>
                  Switch to Shadow <ArrowRight size={13} />
                </button>
              </div>
            )}
          </div>
        ) : activeStage === "drills" ? (
          <div className="adaptive-list">
            {exercises.length > 0 ? (
              <>
                <div className="adaptive-banner">
                  <div>
                    <strong>Oral Grammar Drills ({exercises.length})</strong>
                    <p>
                      Adapted directly from this chapter&apos;s exercises. Answer aloud with Samantha AI — reveal a hint or
                      sample answer only when you want to check yourself.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="paper-btn primary"
                    onClick={() => {
                      onSayToSamantha(
                        `Let's run the oral grammar drills from "${material.title}" together! Start with exercise 1, prompt me clearly, listen to my spoken ${targetLanguage.name} answer, and explain any slip using simple ${baseLanguage.name} metaphors.`,
                      );
                    }}
                  >
                    <Sparkles size={13} /> Drill all aloud
                  </button>
                </div>

                {exercises.map((ex, idx) => {
                  const isOpen = !!revealedExercises[idx];
                  const kindLabel =
                    ex.kind === "fill_blank"
                      ? "FILL THE BLANK"
                      : ex.kind === "translate"
                        ? `SAY IN ${targetTag}`
                        : ex.kind === "transform"
                          ? "TRANSFORM"
                          : "SPOKEN Q&A";
                  return (
                    <article key={idx} className="exercise-card">
                      <div className="concept-head">
                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                          <span className="drill-step-num">
                            DRILL {idx + 1} / {exercises.length}
                          </span>
                          <span className="focus-badge">{kindLabel}</span>
                          {ex.concept_ref && <span className="dict-pos">{ex.concept_ref}</span>}
                        </div>
                        <button
                          type="button"
                          className="paper-btn primary"
                          style={{ fontSize: 12, padding: "4px 10px" }}
                          onClick={() => {
                            onSayToSamantha(
                              `Let's practice this oral grammar drill aloud: "${ex.prompt}". Prompt me, wait for my spoken ${targetLanguage.name} answer, and coach me with simple metaphors if I get stuck.`,
                            );
                          }}
                        >
                          <Volume2 size={12} /> Try aloud
                        </button>
                      </div>
                      <p className="exercise-prompt">{ex.prompt}</p>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 10 }}>
                        <button
                          type="button"
                          className="paper-btn"
                          style={{ fontSize: 12 }}
                          onClick={() => setRevealedExercises((prev) => ({ ...prev, [idx]: !prev[idx] }))}
                        >
                          {isOpen ? <EyeOff size={12} /> : <Eye size={12} />}
                          {isOpen ? "Hide hint & answer" : "Show hint & sample answer"}
                        </button>
                      </div>
                      {isOpen && (
                        <div className="inline-translation" style={{ flexDirection: "column", gap: 4, marginTop: 10 }}>
                          {ex.hint && (
                            <div style={{ fontSize: 12.5, color: "var(--ink-dim)" }}>
                              <strong>Hint:</strong> {ex.hint}
                            </div>
                          )}
                          {ex.sample_answer && (
                            <div style={{ fontSize: 14.5, color: "var(--ink)", fontWeight: 500 }}>
                              <div>
                                {renderAnnotatedText(ex.sample_answer, highlightTermSet, (w) =>
                                  openWordLookup(w, ex.sample_answer ?? ""),
                                )}
                                {renderLineTransPill(`ex:${idx}`, ex.sample_answer)}
                              </div>
                              {renderLineTransBox(`ex:${idx}`, ex.sample_answer)}
                            </div>
                          )}
                        </div>
                      )}
                    </article>
                  );
                })}
              </>
            ) : (
              <div className="adaptive-banner">
                <div>
                  <strong>Spoken Practice Drills on &ldquo;{material.title}&rdquo;</strong>
                  <p>
                    Pick an oral drill mode above (Grammar Transform, Rapid Q&amp;A, Recall &amp; Retell, or Exam Prep)
                    and Samantha AI will run spoken drills anchored directly to this material.
                  </p>
                </div>
                <button
                  type="button"
                  className="paper-btn primary"
                  onClick={() => {
                    const activeDm =
                      advancedDrillModes.find((d) => d.id === activeDrillMode) ?? advancedDrillModes[0];
                    onSayToSamantha(
                      `Let's start a "${activeDm?.title ?? "Rapid Q&A"}" oral drill based on "${material.title}". Give me prompt 1 and wait for my spoken ${targetLanguage.name} response.`,
                    );
                  }}
                >
                  <Sparkles size={13} /> Start drill aloud
                </button>
              </div>
            )}
          </div>
        ) : (
          <div className="drill-list">
            {sentences.map((sent, idx) => {
              const isActive = idx === selectedIdx;
              const rowChunks = sentencePhrases[idx] ?? [sent];
              const useChunks = isActive && chunkedDrills && rowChunks.length > 1;
              const isRowTransOpen = rowTransOverride[idx] ?? showTranslation;
              const enPhrase = useChunks && activePhraseIdx > 0 ? (rowChunks[activePhraseIdx - 1] ?? sent) : sent;
              const enLookupKey = `${baseLanguage.code}:${enPhrase}`;
              const enText = translations[enLookupKey] ?? (enPhrase === sent ? translations[sent] : undefined);
              const isTranslating = !!translatingKeys[enLookupKey];
              const isSaved = !!savedKeys[sent];

              const inlineTransButton = (
                <button
                  type="button"
                  className={`inline-trans-btn ${isRowTransOpen ? "active" : ""}`}
                  aria-label={
                    isRowTransOpen
                      ? `Hide ${baseLanguage.name} translation for sentence ${idx + 1}`
                      : `Translate sentence ${idx + 1} to ${baseLanguage.name}`
                  }
                  title={
                    isRowTransOpen
                      ? `Hide ${baseLanguage.name} translation`
                      : `Translate this line to ${baseLanguage.name}`
                  }
                  onClick={(e) => {
                    e.stopPropagation();
                    const nextOpen = !isRowTransOpen;
                    setRowTransOverride((prev) => ({ ...prev, [idx]: nextOpen }));
                    if (nextOpen) requestTranslation(enPhrase);
                  }}
                >
                  <Languages size={10} />
                  <span>{baseTag}</span>
                </button>
              );

              return (
                <div
                  key={`${material.id}-${idx}`}
                  ref={(el) => {
                    itemRefs.current[idx] = el;
                  }}
                  className={`drill-row ${isActive ? "active" : ""}`}
                  onClick={() => {
                    if (!isActive) jumpToSentence(idx);
                  }}
                >
                  <div className="drill-row-top">
                    <span className="drill-step-num">
                      {idx + 1} / {sentences.length}
                      {useChunks && (
                        <>
                          {" · "}
                          {activePhraseIdx === 0
                            ? fullSentenceLabel
                            : `${partWord} ${activePhraseIdx}/${rowChunks.length}`}
                        </>
                      )}
                    </span>
                    {isActive && drillData?.grammar_focus && (
                      <span className="focus-badge">{drillData.grammar_focus}</span>
                    )}
                  </div>

                  {useChunks && activePhraseIdx > 0 ? (
                    <p className="drill-german chunked">
                      {rowChunks.map((ch, pIdx) => {
                        const isCur = pIdx + 1 === activePhraseIdx;
                        const isDone = pIdx + 1 < activePhraseIdx;
                        return (
                          <span
                            key={pIdx}
                            className={`phrase-span ${isCur ? "current" : isDone ? "done" : "upcoming"}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              jumpToPhrase(pIdx + 1);
                            }}
                          >
                            {isCur ? renderAnnotatedText(ch, highlightTermSet, (w) => openWordLookup(w, sent)) : ch}
                            {pIdx < rowChunks.length - 1 ? " " : ""}
                          </span>
                        );
                      })}
                      {inlineTransButton}
                    </p>
                  ) : (
                    <p className="drill-german">
                      {renderAnnotatedText(sent, highlightTermSet, (w) => openWordLookup(w, sent))}
                      {inlineTransButton}
                    </p>
                  )}

                  {isRowTransOpen && (
                    <div className={`inline-translation ${isActive ? "in-active" : ""}`}>
                      {useChunks && activePhraseIdx > 0 && (
                        <span className="translation-label">{`${baseTag} · ${activePhraseIdx}`}</span>
                      )}
                      <span>{isTranslating ? "Translating…" : (enText ?? "")}</span>
                    </div>
                  )}

                  {useChunks && (
                    <div className="phrase-stepper" onClick={(e) => e.stopPropagation()}>
                      {rowChunks.map((_, pIdx) => (
                        <button
                          key={pIdx}
                          type="button"
                          className={`phrase-step-btn ${activePhraseIdx === pIdx + 1 ? "active" : ""}`}
                          onClick={() => jumpToPhrase(pIdx + 1)}
                        >
                          {partWord} {pIdx + 1}
                        </button>
                      ))}
                      <button
                        type="button"
                        className={`phrase-step-btn full ${activePhraseIdx === 0 ? "active" : ""}`}
                        onClick={() => jumpToPhrase(0)}
                      >
                        {fullSentenceLabel}
                      </button>
                    </div>
                  )}

                  {isActive && (
                    <>
                      {drillData?.instruction && <p className="drill-instr">{drillData.instruction}</p>}

                      {((drillData?.focus_words && drillData.focus_words.length > 0) ||
                        (material.key_terms.length > 0 && idx === 0)) && (
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
                          {(drillData?.focus_words?.length ? drillData.focus_words : material.key_terms.slice(0, 4)).map(
                            (w) => (
                              <button
                                key={w}
                                type="button"
                                className="word-chip clickable"
                                title={`Look up "${w}" & save as flashcard`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  openWordLookup(w, sent);
                                }}
                              >
                                {w}
                              </button>
                            ),
                          )}
                        </div>
                      )}

                      <div className="drill-row-actions" onClick={(e) => e.stopPropagation()}>
                        <button
                          className="paper-btn"
                          disabled={idx === 0}
                          onClick={() => jumpToSentence(idx - 1)}
                          title="Previous sentence"
                        >
                          <ArrowLeft size={14} /> Prev
                        </button>
                        <button
                          className="paper-btn"
                          onClick={() =>
                            onSayToSamantha(`Please say this ${targetLanguage.name} line slowly: "${focusedGermanText}"`)
                          }
                        >
                          <Volume2 size={14} /> Hear slowly
                        </button>
                        <button
                          className={`paper-btn ${isSaved ? "sage" : ""}`}
                          disabled={isSaved}
                          onClick={() => void handleSaveActive()}
                        >
                          {isSaved ? <Check size={14} /> : <BookmarkPlus size={14} />}
                          {isSaved ? "Saved" : "Save"}
                        </button>
                        <button
                          className="paper-btn primary"
                          onClick={() => {
                            if (useChunks && activePhraseIdx > 0) {
                              const nextP = activePhraseIdx < rowChunks.length ? activePhraseIdx + 1 : 0;
                              jumpToPhrase(nextP);
                            } else if (idx < sentences.length - 1) {
                              jumpToSentence(idx + 1);
                            }
                          }}
                          disabled={!useChunks && idx >= sentences.length - 1}
                        >
                          {useChunks && activePhraseIdx > 0
                            ? activePhraseIdx < rowChunks.length
                              ? `${partWord} ${activePhraseIdx + 1}`
                              : fullSentenceLabel
                            : "Next"}{" "}
                          <ArrowRight size={14} />
                        </button>
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Docked "Try Saying Aloud" Line Strip when Samantha quotes a line during Teach / Drills */}
      {!secondarySurface &&
        activeStage === "teach" &&
        (incomingDrill?.german_cue || teachCueLine) && (
          <div className="ws-feedback-strip" role="region" aria-label="Current line to read aloud">
            <div className="ws-fb-head">
              <span>SAMANTHA AI&apos;S LINE · TRY SAYING ALOUD</span>
              <button
                className="close-x"
                onClick={() => {
                  setTeachCueLine("");
                  onDismissSurface();
                }}
                aria-label="Dismiss"
              >
                <X size={15} />
              </button>
            </div>
            <div style={{ fontSize: 17, fontWeight: 500, color: "var(--ink)", lineHeight: 1.45 }}>
              {renderAnnotatedText(
                incomingDrill?.active_phrase || incomingDrill?.german_cue || teachCueLine,
                highlightTermSet,
                (w) => openWordLookup(w, incomingDrill?.german_cue || teachCueLine),
              )}
              {renderLineTransPill(
                `teach-cue:${incomingDrill?.active_phrase || incomingDrill?.german_cue || teachCueLine}`,
                incomingDrill?.active_phrase || incomingDrill?.german_cue || teachCueLine,
              )}
            </div>
            {renderLineTransBox(
              `teach-cue:${incomingDrill?.active_phrase || incomingDrill?.german_cue || teachCueLine}`,
              incomingDrill?.active_phrase || incomingDrill?.german_cue || teachCueLine,
              incomingDrill?.english_translation,
            )}
            <div style={{ display: "flex", gap: 8, marginTop: 9, flexWrap: "wrap" }}>
              <button
                type="button"
                className="paper-btn"
                style={{ fontSize: 12, padding: "4px 10px" }}
                onClick={() =>
                  onSayToSamantha(
                    `Please say this ${targetLanguage.name} line slowly once: "${incomingDrill?.active_phrase || incomingDrill?.german_cue || teachCueLine}"`,
                  )
                }
              >
                <Volume2 size={12} /> Hear slowly
              </button>
              <button
                type="button"
                className="paper-btn primary"
                style={{ fontSize: 12, padding: "4px 10px" }}
                onClick={() => onSelectStage("shadow")}
              >
                Open in Shadow <ArrowRight size={12} />
              </button>
            </div>
          </div>
        )}

      {/* Bottom Docked Feedback Strip (Pronunciation Retries / Corrections / Phrase Breakdowns / Saved notices) */}
      {secondarySurface && (
        <div
          className={`ws-feedback-strip ${secondarySurface.kind === "pronunciation_drill" ? "retry-spotlight" : ""}`}
          role="region"
          aria-label="Coaching card"
        >
          {secondarySurface.kind === "pronunciation_drill" && (
            <div>
              <div className="ws-fb-head">
                <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <RotateCcw size={12} /> Repeat This Word · Try {secondarySurface.data.attempt}/
                  {secondarySurface.data.max_attempts}
                </span>
                <button className="close-x" onClick={onDismissSurface} aria-label="Dismiss">
                  <X size={15} />
                </button>
              </div>
              <div style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap" }}>
                <span className="retry-word">{secondarySurface.data.word}</span>
                {secondarySurface.data.syllables && (
                  <span className="retry-syllables">{secondarySurface.data.syllables}</span>
                )}
                {secondarySurface.data.meaning && (
                  <span style={{ fontSize: 13, color: "var(--ink-dim)" }}>— {secondarySurface.data.meaning}</span>
                )}
              </div>
              {secondarySurface.data.tip && (
                <p style={{ margin: "6px 0 0", fontSize: 13.5, color: "var(--ink)" }}>
                  {secondarySurface.data.tip}
                </p>
              )}
              <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
                <button
                  className="paper-btn"
                  onClick={() =>
                    onSayToSamantha(
                      `Sag das Wort "${secondarySurface.data.word}" bitte noch einmal ganz langsam und deutlich vor.`,
                    )
                  }
                >
                  <Volume2 size={13} /> Hear word slowly
                </button>
                <button
                  className="paper-btn primary"
                  onClick={() => {
                    onDismissSurface();
                    onSayToSamantha("Okay, let's move on to the next part now.");
                  }}
                >
                  Move on <ArrowRight size={13} />
                </button>
              </div>
            </div>
          )}

          {secondarySurface.kind === "correction" && (
            <div>
              <div className="ws-fb-head">
                <span>Natural Upgrade · {secondarySurface.data.category}</span>
                <button className="close-x" onClick={onDismissSurface} aria-label="Dismiss">
                  <X size={15} />
                </button>
              </div>
              <div className="diff-spoken" style={{ fontSize: 13.5 }}>
                {secondarySurface.data.spoken}
              </div>
              <div className="diff-natural" style={{ fontSize: 16.5, marginTop: 2 }}>
                {renderAnnotatedText(secondarySurface.data.natural, highlightTermSet, (w) =>
                  openWordLookup(w, secondarySurface.data.natural),
                )}
                {renderLineTransPill(`corr:${secondarySurface.data.id}`, secondarySurface.data.natural)}
              </div>
              {renderLineTransBox(`corr:${secondarySurface.data.id}`, secondarySurface.data.natural)}
              {secondarySurface.data.explanation && (
                <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--ink-dim)" }}>
                  {secondarySurface.data.explanation}
                </p>
              )}
            </div>
          )}

          {secondarySurface.kind === "phrase_card" && (
            <div>
              <div className="ws-fb-head">
                <span>Phrase Breakdown</span>
                <button className="close-x" onClick={onDismissSurface} aria-label="Dismiss">
                  <X size={15} />
                </button>
              </div>
              <div style={{ fontSize: 17, fontWeight: 500 }}>{secondarySurface.data.phrase}</div>
              {secondarySurface.data.reading && (
                <div style={{ fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--coral)", marginTop: 2 }}>
                  {secondarySurface.data.reading}
                </div>
              )}
              <div style={{ fontSize: 14, marginTop: 4 }}>{secondarySurface.data.translation}</div>
              {secondarySurface.data.note && (
                <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--ink-dim)" }}>
                  {secondarySurface.data.note}
                </p>
              )}
            </div>
          )}

          {secondarySurface.kind === "vocab_saved" && (
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
              <div>
                <div className="ws-fb-head" style={{ marginBottom: 2 }}>
                  <span>Saved to Spaced Repetition</span>
                </div>
                <strong style={{ fontSize: 15 }}>{secondarySurface.data.term}</strong>
                <span style={{ color: "var(--ink-dim)", fontSize: 13.5 }}> — {secondarySurface.data.translation}</span>
              </div>
              <button className="close-x" onClick={onDismissSurface} aria-label="Dismiss">
                <X size={15} />
              </button>
            </div>
          )}

          {secondarySurface.kind === "memory_saved" && (
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13.5 }}>
                <Sparkles size={14} style={{ color: "var(--coral)" }} />
                <span>Remembered: {secondarySurface.data.fact}</span>
              </div>
              <button className="close-x" onClick={onDismissSurface} aria-label="Dismiss">
                <X size={15} />
              </button>
            </div>
          )}
        </div>
      )}

      {/* Contextual Dictionary & Save-to-Flashcards Modal */}
      {lookupWord && (
        <WordLookupModal
          word={lookupWord.word}
          context={lookupWord.context}
          targetLanguage={targetLanguage}
          baseLanguage={baseLanguage}
          connected={connected}
          alreadySaved={savedTermSet.has(lookupWord.word.toLowerCase())}
          onSaveCard={onSaveWordCard}
          onHearWord={(w) =>
            onSayToSamantha(`Please pronounce the ${targetLanguage.name} word "${w}" slowly and clearly once.`)
          }
          onOpenFlashcards={() => {
            setLookupWord(null);
            onSelectStage("flashcards");
          }}
          onClose={() => setLookupWord(null)}
        />
      )}
    </aside>
  );
}
