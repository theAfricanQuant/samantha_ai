import { useCallback, useEffect, useRef, useState } from "react";
import { VoiceAudioEngine } from "../lib/audioEngine";
import type { ActiveSurface, PresencePhase } from "../types";

export interface UseVoiceSessionOptions {
  onLedgerChanged: () => void;
}

export function useVoiceSession({ onLedgerChanged }: UseVoiceSessionOptions) {
  const [connected, setConnected] = useState(false);
  const [sessionMode, setSessionMode] = useState<"live" | "demo" | null>(null);
  const [activeModel, setActiveModel] = useState<string>("");
  const [phase, setPhase] = useState<PresencePhase>("idle");
  const [muted, setMuted] = useState(false);
  const [manualPaused, setManualPaused] = useState(false);
  const [peekPaused, setPeekPaused] = useState(false);
  const [tutorCaption, setTutorCaption] = useState("");
  const [tutorCaptionFinal, setTutorCaptionFinal] = useState(false);
  const [userCaption, setUserCaption] = useState("");
  const [surface, setSurface] = useState<ActiveSurface | null>(null);
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const audioRef = useRef<VoiceAudioEngine | null>(null);
  const demoPulseUntilRef = useRef<number>(0);
  const manualPausedRef = useRef<boolean>(false);
  const peekPausedRef = useRef<boolean>(false);
  const effectivePausedRef = useRef<boolean>(false);

  const syncEffectivePause = useCallback((nextManual: boolean, nextPeek: boolean) => {
    manualPausedRef.current = nextManual;
    peekPausedRef.current = nextPeek;
    const nextEffective = nextManual || nextPeek;
    if (nextEffective !== effectivePausedRef.current) {
      effectivePausedRef.current = nextEffective;
      void audioRef.current?.setPaused(nextEffective);
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "pause", paused: nextEffective }));
      }
    }
  }, []);

  const getAudio = useCallback(() => {
    if (!audioRef.current) {
      audioRef.current = new VoiceAudioEngine();
    }
    return audioRef.current;
  }, []);

  const stopSession = useCallback(() => {
    const ws = wsRef.current;
    if (ws) {
      if (ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ type: "end_session" }));
        } catch {
          /* ignore */
        }
      }
      ws.close();
      wsRef.current = null;
    }
    audioRef.current?.flushPlayback();
    audioRef.current?.stopMic();
    audioRef.current?.setMuted(false);
    void audioRef.current?.setPaused(false);
    setConnected(false);
    setSessionMode(null);
    setPhase("idle");
    setMuted(false);
    manualPausedRef.current = false;
    peekPausedRef.current = false;
    effectivePausedRef.current = false;
    setManualPaused(false);
    setPeekPaused(false);
  }, []);

  const startSession = useCallback(
    async (opts: {
      mode: "auto" | "live" | "demo";
      scenarioId: string;
      materialId?: string;
      drillMode?: string;
      initialPrompt?: string;
      initialPromptSilent?: boolean;
    }) => {
      stopSession();
      setError(null);
      setPhase("connecting");
      setTutorCaption("");
      setTutorCaptionFinal(false);
      setUserCaption("");

      const audio = getAudio();
      audio.setMuted(false);
      await audio.setPaused(false);
      await audio.playWakeChime();

      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const params = new URLSearchParams({
        mode: opts.mode,
        scenario_id: opts.scenarioId,
      });
      if (opts.materialId !== undefined) params.set("material_id", opts.materialId);
      if (opts.drillMode) params.set("drill_mode", opts.drillMode);
      const pendingPrompt = opts.initialPrompt?.trim() ?? "";
      if (pendingPrompt) params.set("skip_opening", "1");
      const url = `${proto}//${window.location.host}/ws/live?${params.toString()}`;
      const ws = new WebSocket(url);
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;

      let micStarted = false;
      let initialPromptSent = false;
      const ensureMicStarted = async () => {
        if (micStarted) return;
        micStarted = true;
        try {
          await audio.startMic((pcmChunk) => {
            if (ws.readyState === WebSocket.OPEN) {
              ws.send(pcmChunk);
            }
          });
        } catch (micErr) {
          setMuted(true);
          setError(
            micErr instanceof Error
              ? `Microphone unavailable (${micErr.message}) — you can still type or tap chips below.`
              : "Microphone unavailable — you can still type or tap chips below.",
          );
        }
      };

      ws.onopen = () => {
        setConnected(true);
      };

      ws.onmessage = (event) => {
        if (event.data instanceof ArrayBuffer) {
          audio.enqueuePcm24k(event.data);
          return;
        }
        let msg: Record<string, unknown>;
        try {
          msg = JSON.parse(String(event.data));
        } catch {
          return;
        }

        const type = msg.type;
        if (type === "session_ready") {
          setSessionMode(msg.mode === "live" ? "live" : "demo");
          setActiveModel(String(msg.model ?? ""));
          // Start mic only once Gemini Live handshake is ready (prevents premature PCM frames)
          void ensureMicStarted();
          // If session was launched from a specific button or typed message, send it ONCE right now
          if (pendingPrompt && !initialPromptSent && ws.readyState === WebSocket.OPEN) {
            initialPromptSent = true;
            ws.send(
              JSON.stringify({
                type: opts.initialPromptSilent ? "stage_cue" : "text",
                text: pendingPrompt,
              }),
            );
          }
          return;
        }
        if (type === "state") {
          const next = String(msg.phase ?? "listening") as PresencePhase;
          setPhase(next);
          if (next === "speaking" && wsRef.current) {
            demoPulseUntilRef.current = performance.now() + 1400;
          }
          return;
        }
        if (type === "interrupted") {
          audio.flushPlayback();
          return;
        }
        if (type === "transcript") {
          const text = String(msg.text ?? "");
          if (msg.role === "tutor") {
            setTutorCaption(text);
            setTutorCaptionFinal(Boolean(msg.final));
          } else {
            setUserCaption(text);
          }
          return;
        }
        if (type === "surface") {
          const kind = String(msg.kind ?? "");
          if (kind === "dismiss") {
            setSurface(null);
          } else if (
            kind === "drill_prompt" ||
            kind === "pronunciation_drill" ||
            kind === "phrase_card" ||
            kind === "correction" ||
            kind === "vocab_saved" ||
            kind === "memory_saved"
          ) {
            setSurface({ kind, data: msg.data } as ActiveSurface);
            if (kind !== "phrase_card" && kind !== "drill_prompt" && kind !== "pronunciation_drill") {
              onLedgerChanged();
            }
          }
          return;
        }
        if (type === "session_saved") {
          onLedgerChanged();
          return;
        }
        if (type === "error") {
          setError(String(msg.message ?? "Session error"));
        }
      };

      ws.onclose = () => {
        if (wsRef.current === ws) {
          wsRef.current = null;
          audio.flushPlayback();
          audio.stopMic();
          setConnected(false);
          setPhase("idle");
        }
      };

      ws.onerror = () => {
        setError("Could not reach the backend WebSocket. Make sure the FastAPI server is running on :8787.");
      };
    },
    [getAudio, onLedgerChanged, stopSession],
  );

  const sendText = useCallback((text: string) => {
    const trimmed = text.trim();
    const ws = wsRef.current;
    if (!trimmed || !ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type: "text", text: trimmed }));
  }, []);

  const sendStageCue = useCallback((text: string) => {
    const trimmed = text.trim();
    const ws = wsRef.current;
    if (!trimmed || !ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type: "stage_cue", text: trimmed }));
  }, []);

  /** Immediately stop current audio playback (unpausing if paused) and send a silent interactive cue. */
  const interruptAndCue = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      const ws = wsRef.current;
      if (!trimmed || !ws || ws.readyState !== WebSocket.OPEN) return;
      audioRef.current?.flushPlayback();
      if (effectivePausedRef.current) {
        setManualPaused(false);
        setPeekPaused(false);
        syncEffectivePause(false, false);
      }
      ws.send(JSON.stringify({ type: "stage_cue", text: trimmed }));
    },
    [syncEffectivePause],
  );

  const toggleMute = useCallback(() => {
    setMuted((prev) => {
      const next = !prev;
      audioRef.current?.setMuted(next);
      if (next && wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "activity_end" }));
      }
      return next;
    });
  }, []);

  const togglePause = useCallback(() => {
    const nextManual = !manualPausedRef.current;
    // Clicking Resume clears any temporary caption-peek pause too so Resume always resumes
    const nextPeek = nextManual ? peekPausedRef.current : false;
    setManualPaused(nextManual);
    if (!nextManual) setPeekPaused(false);
    syncEffectivePause(nextManual, nextPeek);
  }, [syncEffectivePause]);

  const setCaptionPeekPaused = useCallback(
    (nextPeek: boolean) => {
      setPeekPaused(nextPeek);
      syncEffectivePause(manualPausedRef.current, nextPeek);
    },
    [syncEffectivePause],
  );

  const getEnergies = useCallback(() => {
    const base = audioRef.current?.getEnergies() ?? { mic: 0, tutor: 0 };
    if (sessionMode === "demo" && performance.now() < demoPulseUntilRef.current) {
      const t = performance.now() * 0.008;
      return { mic: base.mic, tutor: Math.max(base.tutor, 0.35 + 0.25 * Math.sin(t)) };
    }
    return base;
  }, [sessionMode]);

  useEffect(() => {
    return () => {
      stopSession();
      audioRef.current?.destroy();
    };
  }, [stopSession]);

  const paused = manualPaused || peekPaused;

  return {
    connected,
    sessionMode,
    activeModel,
    phase: paused ? ("idle" as PresencePhase) : phase,
    muted,
    paused,
    manualPaused,
    peekPaused,
    tutorCaption,
    tutorCaptionFinal,
    userCaption,
    surface,
    error,
    setError,
    dismissSurface: () => setSurface(null),
    startSession,
    stopSession,
    sendText,
    sendStageCue,
    interruptAndCue,
    toggleMute,
    togglePause,
    setPeekPaused: setCaptionPeekPaused,
    getEnergies,
  };
}
