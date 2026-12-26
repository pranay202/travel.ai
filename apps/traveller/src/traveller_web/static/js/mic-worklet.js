// Runs on the browser's audio thread: turns microphone samples at the device's own rate into 24 kHz 16-bit PCM and posts
// it to audio.js in 40 ms pieces. Resampling here (not with a 24 kHz AudioContext) because Firefox refuses to connect a
// microphone to a context with a different rate.

const RATE = 24000;
const PIECE = 960; // samples: 40 ms

class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / RATE; // device samples per sample we send
    this.pos = 0;
    this.sum = 0;
    this.count = 0;
    this.last = 0;
    this.out = new Int16Array(PIECE);
    this.filled = 0;
    this.power = 0;
  }

  process(inputs) {
    const channel = inputs[0][0];
    if (!channel) return true;
    for (const sample of channel) {
      this.sum += sample;
      this.count += 1;
      this.pos += 1;
      while (this.pos >= this.step) { // average the samples in each step; a device below 24 kHz repeats the last one
        if (this.count) { this.last = this.sum / this.count; this.sum = 0; this.count = 0; }
        this.pos -= this.step;
        this.push(this.last);
      }
    }
    return true;
  }

  push(value) {
    const v = Math.max(-1, Math.min(1, value));
    this.power += v * v;
    this.out[this.filled] = v < 0 ? v * 0x8000 : v * 0x7fff;
    this.filled += 1;
    if (this.filled < PIECE) return;
    const pcm = this.out.buffer;
    this.port.postMessage({ pcm, level: Math.sqrt(this.power / PIECE) }, [pcm]);
    this.out = new Int16Array(PIECE);
    this.filled = 0;
    this.power = 0;
  }
}

registerProcessor('mic', MicProcessor);
