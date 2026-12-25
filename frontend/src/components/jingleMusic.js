// jingleMusic.js
// "Jingle Bells" (James Lord Pierpont, 1857 - public domain) played live with the
// Web Audio API: a music-box melody, soft piano chords, a bass line and sleigh
// bells. No audio file to download, and it loops until stopped.
//
//   const music = createJingleMusic();
//   music.start();          // returns false if the browser is waiting for a tap
//   music.setMuted(true);
//   music.stop();           // fades out and frees the audio device

const N = { C3: 130.81, D3: 146.83, E3: 164.81, F3: 174.61, G3: 196.0, A3: 220.0, B3: 246.94,
  C4: 261.63, D4: 293.66, E4: 329.63, F4: 349.23, Fs4: 369.99, G4: 392.0, A4: 440.0, B4: 493.88,
  C5: 523.25, D5: 587.33, E5: 659.25, F5: 698.46, G5: 783.99, G2: 98.0, A2: 110.0 };

// melody: [note, beats] for the 16-bar chorus
const MELODY = [
  ['E5', 1], ['E5', 1], ['E5', 2], ['E5', 1], ['E5', 1], ['E5', 2],
  ['E5', 1], ['G5', 1], ['C5', 1.5], ['D5', 0.5], ['E5', 4],
  ['F5', 1], ['F5', 1], ['F5', 1.5], ['F5', 0.5], ['F5', 1], ['E5', 1], ['E5', 1], ['E5', 0.5], ['E5', 0.5],
  ['E5', 1], ['D5', 1], ['D5', 1], ['E5', 1], ['D5', 2], ['G5', 2],
  ['E5', 1], ['E5', 1], ['E5', 2], ['E5', 1], ['E5', 1], ['E5', 2],
  ['E5', 1], ['G5', 1], ['C5', 1.5], ['D5', 0.5], ['E5', 4],
  ['F5', 1], ['F5', 1], ['F5', 1], ['F5', 1], ['F5', 1], ['E5', 1], ['E5', 1], ['E5', 0.5], ['E5', 0.5],
  ['G5', 1], ['G5', 1], ['F5', 1], ['D5', 1], ['C5', 4],
];
// one chord per bar: [bass root, chord tones]
const CH = {
  C: ['C3', ['C4', 'E4', 'G4']], F: ['F3', ['F4', 'A4', 'C5']],
  D: ['D3', ['D4', 'Fs4', 'A4']], G: ['G2', ['G4', 'B4', 'D5']],
};
const BARS = ['C', 'C', 'C', 'C', 'F', 'C', 'D', 'G', 'C', 'C', 'C', 'C', 'F', 'C', 'G', 'C'];
const BPM = 152;
const BEAT = 60 / BPM;
const LOOP_BEATS = BARS.length * 4;

export function createJingleMusic({ volume = 0.16 } = {}) {
  const AC = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext);
  if (!AC) return { start: () => false, stop: () => {}, setMuted: () => {}, isRunning: () => false, onState: () => {} };

  let ctx = null;
  let master = null;
  let noise = null;
  let timer = null;
  let loopStart = 0;
  let nextLoop = 0;
  let muted = false;
  let listeners = [];

  const emit = () => listeners.forEach((f) => { try { f(ctx ? ctx.state : 'closed'); } catch (e) { /* ignore */ } });

  function tone(freq, t, dur, { type = 'triangle', gain = 0.3, attack = 0.005, release = 0.25, detune = 0 } = {}) {
    const o = ctx.createOscillator();
    const g = ctx.createGain();
    o.type = type;
    o.frequency.value = freq;
    o.detune.value = detune;
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(gain, t + attack);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur + release);
    o.connect(g).connect(master);
    o.start(t);
    o.stop(t + dur + release + 0.05);
  }

  function bell(t, gain = 0.09) {
    const src = ctx.createBufferSource();
    src.buffer = noise;
    const hp = ctx.createBiquadFilter();
    hp.type = 'highpass';
    hp.frequency.value = 7000;
    const g = ctx.createGain();
    g.gain.setValueAtTime(gain, t);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.09);
    src.connect(hp).connect(g).connect(master);
    src.start(t);
    src.stop(t + 0.12);
  }

  function scheduleLoop(t0) {
    // melody: a music-box voice (sine + a quiet octave sparkle)
    let b = 0;
    MELODY.forEach(([n, beats]) => {
      const t = t0 + b * BEAT;
      const d = Math.max(0.12, beats * BEAT * 0.8);
      tone(N[n], t, d * 0.55, { type: 'sine', gain: 0.32, release: d * 0.6 });
      tone(N[n] * 2, t, 0.05, { type: 'triangle', gain: 0.06, release: 0.35 });
      b += beats;
    });
    // chords, bass, bells
    BARS.forEach((c, i) => {
      const [root, tones] = CH[c];
      const tb = t0 + i * 4 * BEAT;
      tone(N[root], tb, BEAT * 0.9, { type: 'triangle', gain: 0.22, release: 0.2 });
      tone(N[root] * 1.5, tb + 2 * BEAT, BEAT * 0.9, { type: 'triangle', gain: 0.16, release: 0.2 });
      [1, 3].forEach((k) => tones.forEach((n) => tone(N[n], tb + k * BEAT, BEAT * 0.5, { type: 'sine', gain: 0.05, release: 0.25 })));
      for (let k = 0; k < 8; k++) bell(tb + k * BEAT / 2, k % 2 ? 0.05 : 0.09);
    });
  }

  function pump() {
    if (!ctx) return;
    while (nextLoop < ctx.currentTime + 1.5) {
      scheduleLoop(nextLoop);
      nextLoop += LOOP_BEATS * BEAT;
    }
  }

  function start() {
    if (!ctx) {
      ctx = new AC();
      ctx.onstatechange = emit;
      master = ctx.createGain();
      master.gain.value = muted ? 0 : volume;
      const comp = ctx.createDynamicsCompressor();
      master.connect(comp).connect(ctx.destination);
      noise = ctx.createBuffer(1, Math.floor(ctx.sampleRate * 0.2), ctx.sampleRate);
      const data = noise.getChannelData(0);
      for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
    }
    if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    if (!timer) {
      loopStart = ctx.currentTime + 0.15;
      nextLoop = loopStart;
      pump();
      timer = setInterval(pump, 400);
    }
    emit();
    return ctx.state === 'running';
  }

  function stop() {
    if (timer) { clearInterval(timer); timer = null; }
    if (!ctx) return;
    const c = ctx;
    const m = master;
    ctx = null;
    master = null;
    try {
      m.gain.setTargetAtTime(0, c.currentTime, 0.15);
      setTimeout(() => { c.close().catch(() => {}); }, 700);
    } catch (e) { c.close().catch(() => {}); }
    emit();
  }

  function setMuted(v) {
    muted = !!v;
    if (master && ctx) master.gain.setTargetAtTime(muted ? 0 : volume, ctx.currentTime, 0.08);
  }

  return {
    start, stop, setMuted,
    isRunning: () => !!ctx && ctx.state === 'running',
    onState: (f) => { listeners.push(f); return () => { listeners = listeners.filter((x) => x !== f); }; },
  };
}
