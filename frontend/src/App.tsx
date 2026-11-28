import {
  ChevronDown,
  Compass,
  Eye,
  EyeOff,
  Mic,
  MicOff,
  PanelLeftClose,
  PanelRightClose,
  PanelRightOpen,
  Pause,
  PhoneOff,
  Play,
  Send,
  SlidersHorizontal,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { DrillWorkspace } from "./components/DrillWorkspace";
import { LanguagePairPopover } from "./components/LanguagePairPopover";
import { LedgerDrawer } from "./components/LedgerDrawer";
import { MaterialsDrawer } from "./components/MaterialsDrawer";
import { ScenariosDrawer } from "./components/ScenariosDrawer";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { useVoiceSession } from "./hooks/useVoiceSession";
import { api } from "./lib/api";
import { PresenceRenderer } from "./lib/presenceRenderer";
import type {
  BookItem,
  Catalog,
  CefrLevel,
  CorrectionItem,
  DrillMode,
  Health,
  InstructionMode,
  MaterialItem,
  MemoryItem,
  Profile,
  ReviewRating,
  Scenario,
  SessionRecord,
  StrictnessLevel,
  VocabItem,
  WorkspaceStage,
} from "./types";

type DrawerKind = "materials" | "scenarios" | "ledger" | "settings" | null;

/** Keep live captions subtitle-sized: show only the active sentence/clause (max ~2 lines). */
function toLiveSubtitleClause(fullText: string, maxChars = 96): string {
  const clean = fullText.replace(/\s+/g, " ").trim();
  if (!clean) return "";
  if (clean.length <= maxChars) return clean;

  // Split into sentences and take the latest sentence (combine short trailing fragment with prior sentence if it fits)
  const sentences = clean
    .split(/(?<=[.!?…])\s+/)
    .map((s) => s.trim())
    .filter(Boolean);
  let latest = sentences[sentences.length - 1] ?? clean;
  if (sentences.length >= 2 && latest.length < 34) {
    const combined = `${sentences[sentences.length - 2]} ${latest}`;
    if (combined.length <= maxChars + 14) {
      latest = combined;
    }
  }
  if (latest.length <= maxChars) return latest;

  // If the current sentence is still >2 lines, take the latest clause (split on , ; : — –)
  const clauses = latest
    .split(/(?<=[,;:\u2014\u2013])\s+/)
    .map((c) => c.trim())
    .filter(Boolean);
  let tail = clauses[clauses.length - 1] ?? latest;
  for (let i = clauses.length - 2; i >= 0; i--) {
    const candidate = `${clauses[i]} ${tail}`;
    if (candidate.length <= maxChars) {
      tail = candidate;
    } else {
      break;
    }
  }
  if (tail.length <= maxChars) {
    return tail === latest ? tail : `… ${tail}`;
  }

  // Final word-boundary trim of the trailing ~maxChars so it always fits cleanly in 2 lines
  const words = tail.split(" ");
  const kept: string[] = [];
  let len = 0;
  for (let i = words.length - 1; i >= 0; i--) {
    const w = words[i];
    if (kept.length > 0 && len + w.length + 1 > maxChars - 2) break;
    kept.unshift(w);
    len += w.length + 1;
  }
  return `… ${kept.join(" ")}`;
}

export function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [materials, setMaterials] = useState<MaterialItem[]>([]);
  const [books, setBooks] = useState<BookItem[]>([]);
  const [vocab, setVocab] = useState<VocabItem[]>([]);
  const [corrections, setCorrections] = useState<CorrectionItem[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [sessions, setSessions] = useState<SessionRecord[]>([]);
  const [drawer, setDrawer] = useState<DrawerKind>(null);
  const [openFlashcardsDirect, setOpenFlashcardsDirect] = useState(false);
  const [langPopoverOpen, setLangPopoverOpen] = useState(false);
  const [draftText, setDraftText] = useState("");
  const [showTranslation, setShowTranslation] = useState(false);
  const [showSplitPane, setShowSplitPane] = useState(true);
  const [showLeftPane, setShowLeftPane] = useState(true);
  const [leftPanePct, setLeftPanePct] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem("samantha_left_pane_pct"));
      if (Number.isFinite(saved) && saved >= 22 && saved <= 62) return saved;
    } catch {
      /* ignore */
    }
    return 33;
  });
  const [isResizing, setIsResizing] = useState(false);
  const [activeStage, setActiveStage] = useState<WorkspaceStage>("teach");
  const [captionsVisible, setCaptionsVisible] = useState(true);

  const canvasHostRef = useRef<HTMLDivElement | null>(null);
  const rendererRef = useRef<PresenceRenderer | null>(null);

  const refreshLedger = useCallback(async (lang?: string) => {
    const [h, v, c, m, s, mats, bks] = await Promise.all([
      api.health(),
      api.listVocab(lang),
      api.listCorrections(lang),
      api.listMemories(),
      api.listSessions(),
      api.listMaterials(lang),
      api.listBooks(lang),
    ]);
    setHealth(h);
    setVocab(v);
    setCorrections(c);
    setMemories(m);
    setSessions(s);
    setMaterials(mats);
    setBooks(bks);
  }, []);

  const voice = useVoiceSession({
    onLedgerChanged: () => {
      void refreshLedger(profile?.target_language);
    },
  });

  useEffect(() => {
    void (async () => {
      const [h, cat, prof, scs] = await Promise.all([
        api.health(),
        api.catalog(),
        api.getProfile(),
        api.listScenarios(),
      ]);
      setHealth(h);
      setCatalog(cat);
      setProfile(prof);
      setScenarios(scs);
      setCaptionsVisible(prof.caption_mode !== "off");
      if (prof.drill_mode === "shadow_repeat") {
        setActiveStage("shadow");
      } else if (prof.drill_mode === "teach_lesson") {
        setActiveStage("teach");
      } else {
        setActiveStage("teach");
      }
      await refreshLedger(prof.target_language);
    })();
  }, [refreshLedger]);

  useEffect(() => {
    const el = canvasHostRef.current;
    if (!el) return;
    const renderer = new PresenceRenderer(el);
    rendererRef.current = renderer;
    return () => {
      renderer.destroy();
      rendererRef.current = null;
    };
  }, []);

  useEffect(() => {
    let raf = 0;
    const loop = () => {
      const { mic, tutor } = voice.getEnergies();
      rendererRef.current?.setState(voice.phase, mic, tutor);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [voice]);

  const instructionMode: InstructionMode = profile?.instruction_mode ?? "de_only";

  const activeLanguage = useMemo(() => {
    if (!catalog || !profile) return null;
    return catalog.languages.find((l) => l.code === profile.target_language) ?? catalog.languages[0];
  }, [catalog, profile]);

  const baseLanguage = useMemo(() => {
    if (!catalog || !profile) return null;
    return (
      catalog.languages.find((l) => l.code === profile.native_language) ??
      catalog.languages.find((l) => l.code === "en") ??
      catalog.languages[0]
    );
  }, [catalog, profile]);

  const quickChips = useMemo(() => {
    const tgt = activeLanguage?.name ?? "target language";
    const base = baseLanguage?.name ?? "English";
    if (activeLanguage?.code === "de") {
      return [
        {
          label: "Wiederholen",
          hint: "Repeat slowly",
          silent: false,
          prompt: "Kannst du das bitte noch einmal wiederholen?",
        },
        {
          label: "Grammatik prüfen",
          hint: "Check my grammar & pronunciation",
          silent: false,
          prompt: "Check my grammar and pronunciation on what I just said.",
        },
        {
          label: "Frage stellen",
          hint: `Pause & ask Samantha AI about any word, phrase, or usage (in ${base})`,
          silent: true,
          prompt:
            `[INTERACTIVE QUESTION] Stop the current drill right now, pause gently, and ask me warmly in one short sentence ` +
            `(in ${base}) which ${tgt} word, phrase, or sentence I want to ask about or understand the usage of — then wait silently for my spoken question.`,
        },
        {
          label: "Wort speichern",
          hint: "Save key word to flashcards",
          silent: false,
          prompt: "Save that key German word or expression to my vocabulary deck.",
        },
      ];
    }
    return [
      { label: "Repeat", hint: "Repeat slowly", silent: false, prompt: "Could you repeat that slowly please?" },
      {
        label: "Check pronunciation",
        hint: `Check my ${tgt} pronunciation & grammar`,
        silent: false,
        prompt: `Check my ${tgt} pronunciation and grammar on what I just said.`,
      },
      {
        label: "Ask a question",
        hint: `Pause & ask Samantha AI about any word, phrase, or usage (in ${base})`,
        silent: true,
        prompt:
          `[INTERACTIVE QUESTION] Stop the current drill right now, pause gently, and ask me warmly in one short sentence ` +
          `(in ${base}) which ${tgt} word, phrase, or sentence I want to ask about or understand the usage of — then wait silently for my spoken question.`,
      },
      {
        label: "Save word",
        hint: "Save key word to flashcards",
        silent: false,
        prompt: `Save that key ${tgt} expression to my vocabulary deck.`,
      },
    ];
  }, [activeLanguage, baseLanguage]);

  const activeScenario = useMemo(() => {
    if (!profile) return null;
    return scenarios.find((s) => s.id === profile.active_scenario_id) ?? scenarios[0] ?? null;
  }, [profile, scenarios]);

  const activeMaterial = useMemo(() => {
    if (!profile?.active_material_id) return null;
    return materials.find((m) => m.id === profile.active_material_id) ?? null;
  }, [profile, materials]);

  const dueCount = useMemo(() => vocab.filter((v) => v.due).length, [vocab]);

  const handleUpdateProfile = async (patch: Partial<Profile>) => {
    const updated = await api.patchProfile(patch);
    setProfile(updated);
    if (patch.caption_mode) {
      setCaptionsVisible(patch.caption_mode !== "off");
    }
    if (patch.target_language) {
      await refreshLedger(updated.target_language);
    } else {
      const h = await api.health();
      setHealth(h);
    }
  };

  const launchActiveSession = useCallback(
    (overrides?: {
      scenarioId?: string;
      materialId?: string;
      drillMode?: DrillMode;
      initialPrompt?: string;
      initialPromptSilent?: boolean;
    }) => {
      void voice.startSession({
        mode: "auto",
        scenarioId: overrides?.scenarioId ?? activeScenario?.id ?? "free_talk",
        materialId: overrides?.materialId !== undefined ? overrides.materialId : (profile?.active_material_id ?? ""),
        drillMode: overrides?.drillMode ?? profile?.drill_mode ?? "teach_lesson",
        initialPrompt: overrides?.initialPrompt,
        initialPromptSilent: overrides?.initialPromptSilent,
      });
    },
    [activeScenario, profile, voice],
  );

  const handleSelectStage = useCallback(
    async (nextStage: WorkspaceStage) => {
      setActiveStage(nextStage);
      setShowSplitPane(true);
      const matTitle = activeMaterial?.title ?? "our active lesson";
      const tgtName = activeLanguage?.name ?? "German";
      const baseName = baseLanguage?.name ?? "English";

      if (nextStage === "teach") {
        if (profile?.drill_mode !== "teach_lesson") {
          const updated = await api.patchProfile({ drill_mode: "teach_lesson" });
          setProfile(updated);
        }
        if (voice.connected) {
          voice.sendStageCue(
            `[STAGE: TEACH] Switch seamlessly to Guided Teaching mode on "${matTitle}". ` +
              `Teach concepts & ideas warmly in plain ${baseName} with vivid metaphors, check understanding, ` +
              `and only once in a while invite me to shadow one short ${tgtName} phrase aloud.`,
          );
        }
      } else if (nextStage === "shadow") {
        if (profile?.drill_mode !== "shadow_repeat") {
          const updated = await api.patchProfile({ drill_mode: "shadow_repeat" });
          setProfile(updated);
        }
        if (voice.connected) {
          const coachRule =
            instructionMode === "bilingual_voice"
              ? `bilingual coaching (${tgtName} first, then ${baseName})`
              : `strict ${tgtName} ONLY coaching`;
          voice.sendStageCue(
            `[STAGE: SHADOW] I just moved to the strict Shadowing stage for "${matTitle}". ` +
              `Switch immediately to Phrase-by-Phrase Shadow & Repeat (Nachsprechen) using ${coachRule}. ` +
              `Call show_drill_prompt silently first and lead me through the next line for shadowing.`,
          );
        }
      } else if (nextStage === "drills") {
        const nextDrill: DrillMode =
          profile?.drill_mode && profile.drill_mode !== "teach_lesson" && profile.drill_mode !== "shadow_repeat"
            ? profile.drill_mode
            : "grammar_transform";
        if (profile?.drill_mode !== nextDrill) {
          const updated = await api.patchProfile({ drill_mode: nextDrill });
          setProfile(updated);
        }
        if (voice.connected) {
          voice.sendStageCue(
            `[STAGE: DRILLS] I switched to the Oral Drills stage ("${nextDrill}") for "${matTitle}". ` +
              `Run crisp spoken drills one prompt at a time and listen to my ${tgtName} response.`,
          );
        }
      } else if (nextStage === "flashcards") {
        if (voice.connected) {
          voice.sendStageCue(
            `[STAGE: FLASHCARDS] I just switched to my Flashcards stage to flip through my saved ${tgtName} deck. ` +
              `Give one tiny warm 1-sentence acknowledgment that you're right here if I want usage examples, nuance, ` +
              `or a quick quiz, then stay quiet and let me focus until I speak or ask.`,
          );
        }
      }
    },
    [activeMaterial, activeLanguage, baseLanguage, profile?.drill_mode, voice, instructionMode],
  );

  const handleStartOrStop = () => {
    if (voice.connected) {
      voice.stopSession();
      return;
    }
    launchActiveSession();
  };

  const handleSelectScenario = async (scenarioId: string) => {
    await handleUpdateProfile({ active_scenario_id: scenarioId });
    if (voice.connected) {
      launchActiveSession({ scenarioId });
    }
  };

  const handleSendDraft = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draftText.trim()) return;
    if (!voice.connected) {
      const text = draftText.trim();
      setDraftText("");
      launchActiveSession({ initialPrompt: text, initialPromptSilent: false });
      return;
    }
    voice.sendText(draftText);
    setDraftText("");
  };

  const rawTutorCaption =
    voice.tutorCaption || (!voice.connected ? (activeLanguage?.greeting ?? "Speak whenever you're ready.") : "");
  const displayedTutorCaption = useMemo(() => toLiveSubtitleClause(rawTutorCaption, 94), [rawTutorCaption]);

  const phaseText = voice.paused
    ? "Paused"
    : voice.phase === "idle"
      ? health?.live_available
        ? "Ready to speak"
        : "Demo ready · Add GEMINI_API_KEY"
      : voice.phase === "connecting"
        ? "Waking..."
        : voice.phase === "speaking"
          ? voice.sessionMode === "demo"
            ? "Samantha AI · Demo"
            : "Samantha AI"
          : voice.phase === "thinking"
            ? "Thinking..."
            : voice.muted
              ? "Mic muted"
              : "Listening";

  const handleStartResize = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const startEl = e.currentTarget;
    startEl.setPointerCapture(e.pointerId);
    setIsResizing(true);

    const onMove = (ev: PointerEvent) => {
      const vw = Math.max(window.innerWidth, 1);
      const rawPct = (ev.clientX / vw) * 100;
      const clamped = Math.max(22, Math.min(62, Math.round(rawPct * 10) / 10));
      setLeftPanePct(clamped);
    };

    const onUp = (ev: PointerEvent) => {
      try {
        startEl.releasePointerCapture(ev.pointerId);
      } catch {
        /* ignore */
      }
      setIsResizing(false);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      try {
        const vw = Math.max(window.innerWidth, 1);
        const finalPct = Math.max(22, Math.min(62, Math.round(((ev.clientX / vw) * 100) * 10) / 10));
        window.localStorage.setItem("samantha_left_pane_pct", String(finalPct));
      } catch {
        /* ignore */
      }
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  };

  const resetPaneSplit = () => {
    setLeftPanePct(33);
    try {
      window.localStorage.setItem("samantha_left_pane_pct", "33");
    } catch {
      /* ignore */
    }
  };

  const shellClass = !showLeftPane
    ? "split-shell study-only"
    : showSplitPane
      ? `split-shell with-right ${isResizing ? "is-resizing" : ""}`
      : "split-shell solo";

  return (
    <div
      className={shellClass}
      style={
        showLeftPane && showSplitPane
          ? ({ "--left-pane-pct": `${leftPanePct}%` } as React.CSSProperties)
          : undefined
      }
    >
      {/* LEFT PANE: Samantha Coral Horizon */}
      <section
        className={`split-left ${!showLeftPane ? "is-collapsed" : ""}`}
        aria-label="Samantha AI voice presence"
        aria-hidden={!showLeftPane}
      >
        <header className="left-topbar">
          <div className="brand-lockup" style={{ position: "relative" }}>
            <img
              src="/samantha-wordmark.png"
              alt="Samantha AI"
              className="brand-wordmark"
              draggable={false}
            />
            {activeLanguage && baseLanguage && profile && (
              <button
                type="button"
                className="meta-pill"
                onClick={() => setLangPopoverOpen((v) => !v)}
                title={`Base: ${baseLanguage.name} → Learning: ${activeLanguage.name} (click to switch languages)`}
              >
                <span className="mono">{baseLanguage.code.toUpperCase()}</span>
                <span style={{ opacity: 0.7 }}>→</span>
                <span>{activeLanguage.name}</span>
                <span className="mono">{profile.cefr_level}</span>
                <ChevronDown size={13} style={{ opacity: 0.75 }} />
              </button>
            )}
            {langPopoverOpen && catalog && profile && (
              <LanguagePairPopover
                languages={catalog.languages}
                baseCode={profile.native_language}
                targetCode={profile.target_language}
                cefrLevel={profile.cefr_level}
                connected={voice.connected}
                onApply={async (newBase, newTarget, newLevel) => {
                  const updated = await api.patchProfile({
                    native_language: newBase,
                    target_language: newTarget,
                    cefr_level: newLevel,
                  });
                  setProfile(updated);
                  await refreshLedger(updated.target_language);
                  if (voice.connected) {
                    launchActiveSession({
                      scenarioId: updated.active_scenario_id,
                      materialId: updated.active_material_id,
                      drillMode: updated.drill_mode,
                    });
                  }
                }}
                onClose={() => setLangPopoverOpen(false)}
              />
            )}
          </div>

          <nav className="nav-actions" aria-label="Workspace navigation">
            <button
              className="icon-btn"
              onClick={() => setCaptionsVisible((v) => !v)}
              title={captionsVisible ? "Hide live captions" : "Show live captions"}
            >
              {captionsVisible ? <EyeOff size={14} /> : <Eye size={14} />}
              <span className="btn-text">Captions</span>
            </button>
            <button className="icon-btn" onClick={() => setDrawer("scenarios")} title="Roleplay scenarios">
              <Compass size={14} /> <span className="btn-text">Scenarios</span>
            </button>
            <button className="icon-btn" onClick={() => setDrawer("settings")} title="Voice & settings">
              <SlidersHorizontal size={14} />
            </button>
            {showSplitPane && (
              <button
                className="icon-btn"
                onClick={() => setShowLeftPane(false)}
                title="Hide Samantha AI pane (focus full-screen on study workspace)"
                aria-label="Hide Samantha AI pane"
              >
                <PanelLeftClose size={14} />
              </button>
            )}
            <button
              className="icon-btn"
              onClick={() => setShowSplitPane((v) => !v)}
              title={showSplitPane ? "Hide study pane (Samantha AI solo)" : "Show study pane"}
            >
              {showSplitPane ? <PanelRightClose size={14} /> : <PanelRightOpen size={14} />}
            </button>
          </nav>
        </header>

        {/* Centered 3D Presence Ring */}
        <div className="left-stage">
          <div className="presence-wrap">
            <div className="presence-canvas" ref={canvasHostRef} />
            <div className="phase-label">{phaseText}</div>
          </div>
        </div>

        {/* Bottom Captions, Streamlined Chips & Controls */}
        <footer className="dock">
          {voice.error && (
            <div className="status-banner" role="alert">
              {voice.error}
            </div>
          )}

          {captionsVisible && (
            <div className="captions" aria-live="polite">
              {voice.userCaption && <p className="caption-user">&ldquo;{voice.userCaption}&rdquo;</p>}
              {displayedTutorCaption && (
                <p
                  className="caption-tutor"
                  style={!voice.tutorCaption && !voice.connected ? { opacity: 0.78 } : undefined}
                >
                  {displayedTutorCaption}
                </p>
              )}
            </div>
          )}

          {voice.connected && (
            <div className="say-chips" aria-label="Quick voice commands">
              {quickChips.map((chip) => (
                <button
                  key={chip.label}
                  className="say-chip"
                  title={chip.hint}
                  onClick={() => {
                    if (chip.silent) {
                      voice.interruptAndCue(chip.prompt);
                    } else {
                      voice.sendText(chip.prompt);
                    }
                  }}
                >
                  {chip.label}
                </button>
              ))}
            </div>
          )}

          <div className="controls-bar">
            <div className="controls-voice-row">
              <button className={`mic-btn ${voice.connected ? "active" : ""}`} onClick={handleStartOrStop}>
                {voice.connected ? (
                  <>
                    <PhoneOff size={16} /> End
                  </>
                ) : (
                  <>
                    <Mic size={16} /> {health?.live_available ? "Start speaking" : "Start Demo"}
                  </>
                )}
              </button>

              {voice.connected && (
                <button
                  className={`pause-btn ${voice.paused ? "paused" : ""}`}
                  onClick={voice.togglePause}
                  title={voice.paused ? "Resume session" : "Pause Samantha AI & microphone"}
                >
                  {voice.paused ? (
                    <>
                      <Play size={15} /> Resume
                    </>
                  ) : (
                    <>
                      <Pause size={15} /> Pause
                    </>
                  )}
                </button>
              )}

              {voice.connected && !voice.paused && (
                <button
                  className={`mute-btn ${voice.muted ? "muted" : ""}`}
                  onClick={voice.toggleMute}
                  title={voice.muted ? "Unmute microphone" : "Mute microphone"}
                  aria-label={voice.muted ? "Unmute microphone" : "Mute microphone"}
                >
                  {voice.muted ? <MicOff size={17} /> : <Mic size={17} />}
                </button>
              )}
            </div>

            <form className="text-input-form" onSubmit={handleSendDraft}>
              <input
                value={draftText}
                onChange={(e) => setDraftText(e.target.value)}
                placeholder={voice.connected ? "Type a reply..." : "Or type to begin..."}
                aria-label="Type a message"
              />
              <button type="submit" className="send-btn" aria-label="Send message">
                <Send size={14} />
              </button>
            </form>
          </div>
        </footer>
      </section>

      {/* DRAGGABLE SPLIT RESIZER */}
      {showLeftPane && showSplitPane && (
        <div
          className={`split-resizer ${isResizing ? "dragging" : ""}`}
          role="separator"
          aria-orientation="vertical"
          aria-label="Drag to resize Samantha AI and study panes (double-click to reset)"
          title="Drag to resize panes · Double-click to reset"
          onPointerDown={handleStartResize}
          onDoubleClick={resetPaneSplit}
        >
          <span className="split-resizer-grip" />
        </div>
      )}

      {/* RIGHT PANE: Target Language Drill Workspace */}
      {showSplitPane && profile && catalog && activeLanguage && baseLanguage && (
        <DrillWorkspace
          material={activeMaterial}
          targetLanguage={activeLanguage}
          baseLanguage={baseLanguage}
          drillModes={catalog.drill_modes}
          activeDrillMode={profile.drill_mode}
          activeStage={activeStage}
          samanthaVisible={showLeftPane}
          onToggleSamanthaPane={() => setShowLeftPane((v) => !v)}
          instructionMode={instructionMode}
          strictness={profile.strictness ?? "balanced"}
          chunkedDrills={profile.chunked_drills ?? true}
          surface={voice.surface}
          tutorCaption={voice.tutorCaption}
          connected={voice.connected}
          showTranslation={showTranslation}
          repeatMispronounced={profile.repeat_mispronounced ?? true}
          vocab={vocab}
          dueCount={dueCount}
          onSelectStage={(stage) => void handleSelectStage(stage)}
          onToggleTranslation={() => setShowTranslation((v) => !v)}
          onToggleRepeatMispronounced={async () => {
            const next = !(profile.repeat_mispronounced ?? true);
            await handleUpdateProfile({ repeat_mispronounced: next });
            if (voice.connected) {
              voice.sendText(
                next
                  ? "From now on, please pause and make me repeat every German word I mispronounce one after another before moving on."
                  : "From now on, let's keep moving forward without stopping for isolated word retries.",
              );
            }
          }}
          onToggleChunkedDrills={async () => {
            const next = !(profile.chunked_drills ?? true);
            await handleUpdateProfile({ chunked_drills: next });
            if (voice.connected) {
              voice.sendText(
                next
                  ? "From now on, break long German sentences into short phrases (Teil 1, Teil 2...) one at a time, then put the whole sentence together before moving on."
                  : "From now on, let's drill full sentences directly without splitting into short phrases.",
              );
            }
          }}
          onSelectDrillMode={async (mode: DrillMode) => {
            await handleUpdateProfile({ drill_mode: mode });
            if (voice.connected) {
              const dm = catalog.drill_modes.find((d) => d.id === mode);
              voice.sendStageCue(
                `[STAGE: DRILLS] Switch active oral drill mode to "${dm?.title ?? mode}" (${mode}) on "${activeMaterial?.title ?? "our material"}". Give me the first prompt now.`,
              );
            }
          }}
          onSelectStrictness={async (level: StrictnessLevel) => {
            await handleUpdateProfile({ strictness: level });
            if (voice.connected) {
              const tgt = activeLanguage.name;
              const note =
                level === "gentle"
                  ? `Switch pronunciation strictness to GENTLE: only stop for clear ${tgt} mistakes that affect understanding.`
                  : level === "balanced"
                    ? `Switch pronunciation strictness to BALANCED: catch ${tgt} vowel quality, signature consonants, and word endings, and drill shaky words one-by-one.`
                    : level === "strict"
                      ? `Switch pronunciation strictness to STRICT: be a high-precision ${tgt} dialect coach on vowel length, articulation, and stress — drill every shaky word one-by-one until crisp.`
                      : `Switch pronunciation strictness to NATIVE: require near-native ${tgt} vowel clarity, rhythm, and cadence before advancing.`;
              voice.sendText(note);
            }
          }}
          onSelectInstructionMode={async (mode: InstructionMode) => {
            await handleUpdateProfile({ instruction_mode: mode });
            if (voice.connected) {
              const tgt = activeLanguage.name;
              const base = baseLanguage.name;
              if (mode === "bilingual_voice") {
                voice.sendText(
                  `From now on, please give each short coaching instruction in ${tgt} first, immediately repeat the instruction in ${base}, and then say the ${tgt} drill phrase cleanly for me to repeat.`,
                );
              } else {
                voice.sendText(
                  `From now on, please speak your coaching instructions in ${tgt} only (switch to ${base} only if I ask you to explain something).`,
                );
              }
            }
          }}
          onOpenMaterials={() => setDrawer("materials")}
          onOpenNotebook={() => {
            setOpenFlashcardsDirect(false);
            setDrawer("ledger");
          }}
          onDismissSurface={voice.dismissSurface}
          onSayToSamantha={(prompt) => {
            if (voice.connected) {
              voice.sendStageCue(prompt);
            } else {
              launchActiveSession({ initialPrompt: prompt, initialPromptSilent: true });
            }
          }}
          onSavePhrase={async (phrase, translation, reading) => {
            await api.addVocab({
              language: profile.target_language,
              term: phrase,
              translation,
              reading,
            });
            await refreshLedger(profile.target_language);
          }}
          onSaveWordCard={async (entry) => {
            await api.addVocab({
              language: profile.target_language,
              term: entry.word,
              reading: entry.pronunciation,
              translation: entry.translation,
              definition: entry.definition,
              lemma: entry.lemma,
              part_of_speech: entry.part_of_speech,
              example: entry.context,
              context_translation: entry.context_translation,
              tags: entry.grammar_note ? [entry.grammar_note] : [],
            });
            await refreshLedger(profile.target_language);
          }}
          onReviewVocab={async (id: string, rating: ReviewRating) => {
            await api.reviewVocab(id, rating);
            await refreshLedger(profile.target_language);
          }}
          onAddVocab={async (term, translation, reading) => {
            await api.addVocab({ language: profile.target_language, term, translation, reading });
            await refreshLedger(profile.target_language);
          }}
          onDeleteVocab={async (id) => {
            await api.deleteVocab(id);
            await refreshLedger(profile.target_language);
          }}
          onQuizFlashcards={(cards) => {
            const list = cards.map((c) => `${c.term} (${c.translation})`).join(", ");
            const prompt = `Let's do a quick spoken flashcard quiz! Quiz me one word at a time on my saved ${activeLanguage.name} flashcards: ${list}. Ask me to use each word in a sentence or give its meaning, and wait for my spoken answer before moving on.`;
            if (voice.connected) {
              voice.sendStageCue(prompt);
            } else {
              launchActiveSession({ initialPrompt: prompt, initialPromptSilent: true });
            }
          }}
        />
      )}

      {/* Drawers */}
      {drawer === "materials" && profile && catalog && activeLanguage && (
        <MaterialsDrawer
          targetLanguage={activeLanguage}
          materials={materials}
          books={books}
          jevAvailable={Boolean(health?.jev_available)}
          jevProvider={health?.jev_provider}
          drillModes={catalog.drill_modes}
          activeMaterialId={profile.active_material_id}
          activeDrillMode={profile.drill_mode}
          cefrLevel={profile.cefr_level}
          onSelectLevel={async (lvl: CefrLevel) => {
            await handleUpdateProfile({ cefr_level: lvl });
          }}
          onSelectDrillMode={async (mode: DrillMode) => {
            await handleUpdateProfile({ drill_mode: mode });
            if (mode === "teach_lesson") setActiveStage("teach");
            else if (mode === "shadow_repeat") setActiveStage("shadow");
            else setActiveStage("drills");
            if (voice.connected) launchActiveSession({ drillMode: mode });
          }}
          onSelectMaterial={async (materialId: string) => {
            await handleUpdateProfile({ active_material_id: materialId, drill_mode: "teach_lesson" });
            setActiveStage("teach");
            setShowSplitPane(true);
            if (voice.connected) launchActiveSession({ materialId, drillMode: "teach_lesson" });
          }}
          onAddText={async (title, content, cefr, filterTargetOnly) => {
            const item = await api.addMaterialText({
              title,
              content,
              language: profile.target_language,
              cefr_level: cefr,
              filter_target_only: filterTargetOnly,
            });
            setProfile((p) =>
              p ? { ...p, active_material_id: item.id, cefr_level: item.cefr_level, drill_mode: "teach_lesson" } : p,
            );
            setActiveStage("teach");
            setShowSplitPane(true);
            await refreshLedger(profile.target_language);
            return item;
          }}
          onSmartIngestFile={async (file, title, cefr, filterTargetOnly, pageRange, onProgress) => {
            const res = await api.smartIngestFile(file, {
              title,
              language: profile.target_language,
              cefr_level: cefr,
              page_range: pageRange,
              filter_target_only: filterTargetOnly,
              onProgress,
            });
            if (res.kind === "material") {
              setProfile((p) =>
                p
                  ? {
                      ...p,
                      active_material_id: res.material.id,
                      cefr_level: res.material.cefr_level,
                      drill_mode: "teach_lesson",
                    }
                  : p,
              );
              setActiveStage("teach");
              setShowSplitPane(true);
            }
            await refreshLedger(profile.target_language);
            return res;
          }}
          onSmartIngestUrl={async (url, title, cefr, filterTargetOnly) => {
            const res = await api.smartIngestUrl({
              url,
              title,
              language: profile.target_language,
              cefr_level: cefr,
              filter_target_only: filterTargetOnly,
            });
            if (res.kind === "material") {
              setProfile((p) =>
                p
                  ? {
                      ...p,
                      active_material_id: res.material.id,
                      cefr_level: res.material.cefr_level,
                      drill_mode: "teach_lesson",
                    }
                  : p,
              );
              setActiveStage("teach");
              setShowSplitPane(true);
            }
            await refreshLedger(profile.target_language);
            return res;
          }}
          onDeleteMaterial={async (id) => {
            await api.deleteMaterial(id);
            const prof = await api.getProfile();
            setProfile(prof);
            await refreshLedger(profile.target_language);
          }}
          onActivateBookChapter={async (bookId, chapterIndex, refresh) => {
            const res = await api.activateBookChapter(bookId, chapterIndex, refresh);
            setProfile((p) =>
              p
                ? {
                    ...p,
                    active_material_id: res.material.id,
                    cefr_level: res.material.cefr_level,
                    drill_mode: "teach_lesson",
                  }
                : p,
            );
            setActiveStage("teach");
            setShowSplitPane(true);
            await refreshLedger(profile.target_language);
            if (voice.connected) {
              launchActiveSession({ materialId: res.material.id, drillMode: "teach_lesson" });
            }
            return res;
          }}
          onDeleteBook={async (id) => {
            await api.deleteBook(id);
            await refreshLedger(profile.target_language);
          }}
          onStartDrill={() => launchActiveSession()}
          onClose={() => setDrawer(null)}
        />
      )}

      {drawer === "scenarios" && profile && (
        <ScenariosDrawer
          scenarios={scenarios}
          activeScenarioId={profile.active_scenario_id}
          onSelect={(id) => void handleSelectScenario(id)}
          onCreate={async (body) => {
            const created = await api.createScenario(body);
            setScenarios((prev) => [created, ...prev]);
          }}
          onDelete={async (id) => {
            await api.deleteScenario(id);
            setScenarios((prev) => prev.filter((s) => s.id !== id));
          }}
          onClose={() => setDrawer(null)}
        />
      )}

      {drawer === "ledger" && (
        <LedgerDrawer
          vocab={vocab}
          corrections={corrections}
          memories={memories}
          sessions={sessions}
          initialFlashcards={openFlashcardsDirect}
          connected={voice.connected}
          targetLangCode={profile?.target_language ?? "de"}
          baseTag={baseLanguage?.code.toUpperCase() ?? "EN"}
          onReviewVocab={async (id: string, rating: ReviewRating) => {
            await api.reviewVocab(id, rating);
            await refreshLedger(profile?.target_language);
          }}
          onAddVocab={async (term, translation, reading) => {
            await api.addVocab({ language: profile?.target_language, term, translation, reading });
            await refreshLedger(profile?.target_language);
          }}
          onDeleteVocab={async (id) => {
            await api.deleteVocab(id);
            await refreshLedger(profile?.target_language);
          }}
          onDeleteCorrection={async (id) => {
            await api.deleteCorrection(id);
            await refreshLedger(profile?.target_language);
          }}
          onAddMemory={async (fact) => {
            await api.addMemory(fact);
            await refreshLedger(profile?.target_language);
          }}
          onDeleteMemory={async (id) => {
            await api.deleteMemory(id);
            await refreshLedger(profile?.target_language);
          }}
          onQuizFlashcards={(cards) => {
            const list = cards.map((c) => `${c.term} (${c.translation})`).join(", ");
            const prompt = `Let's do a quick spoken flashcard quiz! Quiz me one word at a time on my saved ${activeLanguage?.name ?? "target"} flashcards: ${list}. Say a prompt or ask me to use each word in a sentence, and wait for my spoken answer before moving to the next card.`;
            if (voice.connected) {
              voice.sendStageCue(prompt);
            } else {
              launchActiveSession({ initialPrompt: prompt, initialPromptSilent: true });
            }
          }}
          onClose={() => {
            setOpenFlashcardsDirect(false);
            setDrawer(null);
          }}
        />
      )}

      {drawer === "settings" && profile && catalog && (
        <SettingsDrawer
          profile={profile}
          catalog={catalog}
          health={health}
          connected={voice.connected}
          onApply={async (patch, reconnectLive) => {
            await handleUpdateProfile(patch);
            if (reconnectLive) {
              launchActiveSession({
                scenarioId: patch.active_scenario_id ?? activeScenario?.id ?? "free_talk",
                materialId: patch.active_material_id ?? profile.active_material_id,
                drillMode: patch.drill_mode ?? profile.drill_mode,
              });
            }
          }}
          onClose={() => setDrawer(null)}
        />
      )}
    </div>
  );
}
