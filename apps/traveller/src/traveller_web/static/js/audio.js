// Sound in and out for one conversation. Both directions are 16-bit little-endian mono PCM at 24 kHz (talk.py AUDIO).

const RATE = 24000;

/** Plays Dora's voice as it arrives. Chunks come faster than real time, so they are scheduled one after another. */
export class Speaker {
  constructor(onChange) {
    this.ctx = new AudioContext();
    this.out = this.ctx.createGain();
    this.out.connect(this.ctx.destination);
    this.playing = new Set();
    this.next = 0;
    this.odd = null; // a sample split across two chunks
    this.onChange = onChange; // called with true when Dora starts speaking, false when she is done
  }

  get speaking() { return this.playing.size > 0; }

  play(buffer) {
    let bytes = new Uint8Array(buffer);
    if (this.odd !== null) {
      const joined = new Uint8Array(bytes.length + 1);
      joined[0] = this.odd;
      joined.set(bytes, 1);
      bytes = joined;
      this.odd = null;
    }
    if (bytes.length % 2) { this.odd = bytes[bytes.length - 1]; bytes = bytes.subarray(0, -1); }
    const n = bytes.length / 2;
    if (!n) return;
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length);
    const audio = this.ctx.createBuffer(1, n, RATE);
    const samples = audio.getChannelData(0);
    for (let i = 0; i < n; i += 1) samples[i] = view.getInt16(i * 2, true) / 0x8000;

    const source = this.ctx.createBufferSource();
    source.buffer = audio;
    source.connect(this.out);
    const at = Math.max(this.next, this.ctx.currentTime + 0.05);
    source.start(at);
    this.next = at + audio.duration;
    const wasQuiet = !this.speaking;
    this.playing.add(source);
    source.onended = () => {
      if (this.playing.delete(source) && !this.speaking) this.onChange(false);
    };
    if (wasQuiet) this.onChange(true);
  }

  /** Drop everything queued: the traveller started talking or typing. */
  stop() {
    const was = this.speaking;
    const sources = [...this.playing];
    this.playing.clear();
    sources.forEach((s) => s.stop());
    this.next = 0;
    this.odd = null;
    if (was) this.onChange(false);
  }

  mute(on) { this.out.gain.value = on ? 0 : 1; }

  close() { this.stop(); this.ctx.close(); }
}

/** The microphone. `send` gets each PCM piece, `onLevel` its loudness from 0 to 1. */
export class Mic {
  constructor(ctx, send, onLevel) { Object.assign(this, { ctx, send, onLevel, stream: null, node: null }); }

  /** Asks for permission. Throws the browser's DOMException when the traveller or the device says no. */
  async start() {
    if (!navigator.mediaDevices?.getUserMedia) throw new DOMException('No microphone here', 'NotSupportedError');
    // Echo cancellation keeps Dora's own voice from the speakers out of the microphone.
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    try {
      await this.ctx.audioWorklet.addModule('/static/js/mic-worklet.js');
      if (!this.stream) return; // stopped while loading
      this.source = this.ctx.createMediaStreamSource(this.stream);
      this.node = new AudioWorkletNode(this.ctx, 'mic', { numberOfOutputs: 0 });
      this.node.port.onmessage = ({ data }) => { this.send(data.pcm); this.onLevel(Math.min(1, data.level * 8)); };
      this.source.connect(this.node);
    } catch (e) {
      this.stop();
      throw e;
    }
  }

  stop() {
    this.stream?.getTracks().forEach((t) => t.stop()); // also turns off the browser's recording light
    if (this.node) { this.node.port.onmessage = null; this.source.disconnect(); }
    this.stream = null;
    this.node = null;
    this.onLevel(0);
  }
}
