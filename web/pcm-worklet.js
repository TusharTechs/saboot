// Microphone -> 16 kHz mono PCM16 chunks (~40 ms), plus a level for the reply-time meter.
class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.t = 0;
    this.sum = 0;
    this.n = 0;
    this.out = [];
  }
  process(inputs) {
    const x = inputs[0] && inputs[0][0];
    if (!x) return true;
    let energy = 0;
    for (let i = 0; i < x.length; i++) {
      energy += x[i] * x[i];
      this.sum += x[i];
      this.n++;
      this.t += 1;
      if (this.t >= this.ratio) {
        this.t -= this.ratio;
        this.out.push(this.sum / this.n);
        this.sum = 0;
        this.n = 0;
      }
    }
    if (this.out.length >= 640) {
      const pcm = new Int16Array(this.out.length);
      for (let i = 0; i < this.out.length; i++) pcm[i] = Math.max(-1, Math.min(1, this.out[i])) * 0x7fff;
      this.port.postMessage({ pcm: pcm.buffer, level: Math.sqrt(energy / x.length) }, [pcm.buffer]);
      this.out = [];
    }
    return true;
  }
}
registerProcessor("mic-processor", MicProcessor);
