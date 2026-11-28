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
      const combined = new Float32Array(this._srcCarry.length + channel.length);
      combined.set(this._srcCarry, 0);
      combined.set(channel, this._srcCarry.length);

      let pos = this._phase;
      while (pos + ratio <= combined.length) {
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
      this.port.postMessage(pcm.buffer, [pcm.buffer]);
    }
    return true;
  }
}

registerProcessor("pcm16-downsampler", Pcm16Downsampler);
