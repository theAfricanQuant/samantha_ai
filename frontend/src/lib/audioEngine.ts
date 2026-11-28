/**
 * Full-duplex Web Audio engine for Gemini Live API:
 * - Captures mic via AudioWorklet, downsamples to 16kHz PCM16 mono, emits ArrayBuffers
 * - Plays incoming 24kHz PCM16 mono chunks seamlessly with instant barge-in flush
 * - Exposes live normalized RMS energy from both mic and tutor AnalyserNodes for the 3D presence
 */

const WORKLET_CODE = `
class Pcm16Downsampler extends AudioWorkletProcessor {
  constructor() {
    super();
    this._outBuffer = [];
    this._srcCarry = new Float32Array(0);
    this._phase = 0;
    this._targetRate = 16000;
    this._chunkSamples = 1600; // 100 ms @ 16 kHz
    this._noiseFloor = 0.004; // ~ -48 dBFS gentle room-hum clamp (preserves VAD silence)
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const channel = input[0];
    const ratio = sampleRate / this._targetRate;

    if (ratio <= 1.01) {
      for (let i = 0; i < channel.length; i++) {
        this._outBuffer.push(channel[i]);
      }
    } else {
      // Combine leftover carry samples with new block for seamless continuous-phase resampling
      const combined = new Float32Array(this._srcCarry.length + channel.length);
      combined.set(this._srcCarry, 0);
      combined.set(channel, this._srcCarry.length);

      let pos = this._phase;
      while (pos + ratio <= combined.length) {
        // Weighted box-average across [pos, pos + ratio) acts as a clean anti-aliasing low-pass filter
        const startIdx = Math.floor(pos);
        const endPos = pos + ratio;
        const endIdx = Math.min(combined.length - 1, Math.floor(endPos));
        let acc = 0;
        let weight = 0;
        for (let i = startIdx; i <= endIdx; i++) {
          const left = Math.max(pos, i);
          const right = Math.min(endPos, i + 1);
          const w = right - left;
          if (w > 0) {
            acc += combined[i] * w;
            weight += w;
          }
        }
        this._outBuffer.push(weight > 0 ? acc / weight : combined[startIdx]);
        pos = endPos;
      }

      const consumed = Math.floor(pos);
      this._srcCarry = combined.slice(consumed);
      this._phase = pos - consumed;
    }

    while (this._outBuffer.length >= this._chunkSamples) {
      const slice = this._outBuffer.splice(0, this._chunkSamples);
      let peak = 0;
      for (let i = 0; i < slice.length; i++) {
        const a = Math.abs(slice[i]);
        if (a > peak) peak = a;
      }
      const pcm = new Int16Array(slice.length);
      if (peak >= this._noiseFloor) {
        for (let i = 0; i < slice.length; i++) {
          const s = Math.max(-1, Math.min(1, slice[i]));
          pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        }
      }
      // Below noiseFloor emits clean digital silence (all 0s) so Gemini VAD detects silence without ASR hallucinations
      this.port.postMessage(pcm.buffer, [pcm.buffer]);
    }
    return true;
  }
}
registerProcessor("pcm16-downsampler", Pcm16Downsampler);
`;

export class VoiceAudioEngine {
  private ctx: AudioContext | null = null;
  private micStream: MediaStream | null = null;
  private micSource: MediaStreamAudioSourceNode | null = null;
  private workletNode: AudioWorkletNode | null = null;
  private micAnalyser: AnalyserNode | null = null;
  private outAnalyser: AnalyserNode | null = null;
  private outGain: GainNode | null = null;
  private micData = new Uint8Array(128);
  private outData = new Uint8Array(128);
  private nextPlayTime = 0;
  private activeSources = new Set<AudioBufferSourceNode>();
  private loadedCtx: AudioContext | null = null;
  private userMuted = false;
  private paused = false;

  async ensureContext(): Promise<AudioContext> {
    if (!this.ctx || this.ctx.state === "closed") {
      this.ctx = new AudioContext();
      this.loadedCtx = null;
      this.outAnalyser = this.ctx.createAnalyser();
      this.outAnalyser.fftSize = 256;
      this.outAnalyser.smoothingTimeConstant = 0.78;
      this.outGain = this.ctx.createGain();
      this.outGain.gain.value = 1.0;
      this.outGain.connect(this.outAnalyser);
      this.outAnalyser.connect(this.ctx.destination);
    }
    if (this.ctx.state === "suspended") {
      await this.ctx.resume();
    }
    if (this.outGain) {
      this.outGain.gain.setValueAtTime(this.paused ? 0 : 1.0, this.ctx.currentTime);
    }
    return this.ctx;
  }

  private async ensureWorkletLoaded(ctx: AudioContext): Promise<void> {
    if (this.loadedCtx === ctx) return;
    try {
      await ctx.audioWorklet.addModule("/pcm16-downsampler.js");
      this.loadedCtx = ctx;
      return;
    } catch {
      // Fallback to inline Blob module if static script is unavailable
    }
    const blob = new Blob([WORKLET_CODE], { type: "application/javascript" });
    const url = URL.createObjectURL(blob);
    try {
      await ctx.audioWorklet.addModule(url);
      this.loadedCtx = ctx;
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  async startMic(onPcmChunk: (buf: ArrayBuffer) => void): Promise<void> {
    this.stopMic();
    const ctx = await this.ensureContext();
    await this.ensureWorkletLoaded(ctx);

    this.micStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });

    this.micSource = ctx.createMediaStreamSource(this.micStream);
    this.micAnalyser = ctx.createAnalyser();
    this.micAnalyser.fftSize = 256;
    this.micAnalyser.smoothingTimeConstant = 0.72;

    try {
      this.workletNode = new AudioWorkletNode(ctx, "pcm16-downsampler");
    } catch {
      // If AudioWorkletGlobalScope was reset, force-reload module once and retry
      this.loadedCtx = null;
      await this.ensureWorkletLoaded(ctx);
      this.workletNode = new AudioWorkletNode(ctx, "pcm16-downsampler");
    }
    this.workletNode.port.onmessage = (ev: MessageEvent<ArrayBuffer>) => {
      if (!this.userMuted && !this.paused) {
        onPcmChunk(ev.data);
      }
    };

    this.micSource.connect(this.micAnalyser);
    this.micSource.connect(this.workletNode);
    // Keep worklet graph alive without playing mic back to speakers
    const silent = ctx.createGain();
    silent.gain.value = 0;
    this.workletNode.connect(silent);
    silent.connect(ctx.destination);
  }

  setMuted(muted: boolean): void {
    this.userMuted = muted;
  }

  async setPaused(paused: boolean): Promise<void> {
    this.paused = paused;
    if (!this.ctx) return;
    if (paused) {
      if (this.outGain) {
        this.outGain.gain.setValueAtTime(0, this.ctx.currentTime);
      }
      if (this.ctx.state === "running") {
        await this.ctx.suspend();
      }
    } else {
      if (this.ctx.state === "suspended") {
        await this.ctx.resume();
      }
      if (this.outGain) {
        this.outGain.gain.setValueAtTime(1.0, this.ctx.currentTime);
      }
    }
  }

  stopMic(): void {
    this.workletNode?.disconnect();
    this.micSource?.disconnect();
    this.micAnalyser?.disconnect();
    this.micStream?.getTracks().forEach((t) => t.stop());
    this.workletNode = null;
    this.micSource = null;
    this.micAnalyser = null;
    this.micStream = null;
  }

  /** Queue a 24kHz little-endian PCM16 mono chunk from Gemini Live for gapless playback. */
  enqueuePcm24k(buffer: ArrayBuffer): void {
    if (!this.ctx || !this.outGain) return;
    const view = new Int16Array(buffer);
    if (view.length === 0) return;

    const float32 = new Float32Array(view.length);
    for (let i = 0; i < view.length; i++) {
      float32[i] = view[i] / 32768;
    }

    const audioBuf = this.ctx.createBuffer(1, float32.length, 24000);
    audioBuf.copyToChannel(float32, 0);

    const src = this.ctx.createBufferSource();
    src.buffer = audioBuf;
    src.connect(this.outGain);

    const now = this.ctx.currentTime;
    const startAt = Math.max(now + 0.015, this.nextPlayTime);
    src.start(startAt);
    this.nextPlayTime = startAt + audioBuf.duration;

    this.activeSources.add(src);
    src.onended = () => {
      this.activeSources.delete(src);
    };
  }

  /** Instant barge-in flush when the user interrupts Samantha. */
  flushPlayback(): void {
    for (const src of this.activeSources) {
      try {
        src.stop();
      } catch {
        /* already ended */
      }
    }
    this.activeSources.clear();
    this.nextPlayTime = 0;
  }

  /** Warm subtle Her-style two-note chime when waking a session. */
  async playWakeChime(): Promise<void> {
    try {
      const ctx = await this.ensureContext();
      const now = ctx.currentTime;
      const notes = [440, 554.37, 659.25]; // A major triad, gentle sine bloom
      notes.forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + idx * 0.09);
        gain.gain.setValueAtTime(0.0001, now + idx * 0.09);
        gain.gain.exponentialRampToValueAtTime(0.045, now + idx * 0.09 + 0.08);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.09 + 0.95);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.09);
        osc.stop(now + idx * 0.09 + 1.0);
      });
    } catch {
      /* autoplay blocked or audio unavailable */
    }
  }

  getEnergies(): { mic: number; tutor: number } {
    let mic = 0;
    let tutor = 0;

    if (this.micAnalyser && !this.userMuted && !this.paused) {
      this.micAnalyser.getByteTimeDomainData(this.micData);
      let sum = 0;
      for (let i = 0; i < this.micData.length; i++) {
        const v = (this.micData[i] - 128) / 128;
        sum += v * v;
      }
      mic = Math.min(1, Math.sqrt(sum / this.micData.length) * 4.5);
    }

    if (this.outAnalyser) {
      this.outAnalyser.getByteTimeDomainData(this.outData);
      let sum = 0;
      for (let i = 0; i < this.outData.length; i++) {
        const v = (this.outData[i] - 128) / 128;
        sum += v * v;
      }
      tutor = Math.min(1, Math.sqrt(sum / this.outData.length) * 4.2);
    }

    return { mic, tutor };
  }

  destroy(): void {
    this.flushPlayback();
    this.stopMic();
    void this.ctx?.close();
    this.ctx = null;
    this.loadedCtx = null;
  }
}
