// The loudest sample, ten times a second. Some browsers (Brave) alter what an
// AnalyserNode reads, against fingerprinting: this reads the recorded sound itself.
registerProcessor("level",class extends AudioWorkletProcessor {
  constructor(){ super(); this.max=0; this.left=sampleRate/10 }
  process([input]){
    for(const channel of input) for(const v of channel) this.max=Math.max(this.max,Math.abs(v));
    if((this.left-=128)<=0){ this.port.postMessage(this.max); this.max=0; this.left=sampleRate/10 }
    return true;
  }
});
