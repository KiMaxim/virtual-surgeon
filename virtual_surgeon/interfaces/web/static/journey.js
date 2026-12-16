// The guided journey: the virtual-surgeon orb, the first-launch intro with voice and captions,
// page transitions, and pausing motion in a hidden tab. Loaded as an ES module after app.js.
//
// Voice: the browser's own speech for now (ElevenLabs comes later, behind a consent gate).
// Browser speech can't be routed through Web Audio, so while it speaks the orb follows word
// boundaries; with ElevenLabs it will follow the real audio level through an AnalyserNode.

const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
let orbCount = 0;

/* ---------- the agent ---------- */
// <vs-orb live state="..."> is the virtual-surgeon agent: React Bits' Strands (a glass sphere of moving
// light). Without "live" it is a still picture of the same agent (menu logos), so the GPU, shared with
// MedGemma, runs at most two agents at a time.
const STATE_LABELS = { idle: "Ready", listening: "Listening", thinking: "Thinking", speaking: "Speaking", paused: "Paused" };
const darkScheme = matchMedia("(prefers-color-scheme: dark)");

// The patient asked for energy 0.77 and speed 2.5; that is how the agent speaks. Calmer at rest, quicker in thought.
const STATE_MOTION = {
  idle: { energy: 0.6, speed: 1.8, listening: false },
  speaking: { energy: 0.77, speed: 2.5, listening: true },
  listening: { energy: 0.77, speed: 2.5, listening: true },
  thinking: { energy: 0.9, speed: 3.2, listening: false },
  paused: { energy: 0.35, speed: 0.8, listening: false },
};

class VsOrb extends HTMLElement {
  static observedAttributes = ["state"];

  connectedCallback() {
    if (this._built) return;
    this._built = true;
    const live = this.hasAttribute("live");
    this.innerHTML = live
      ? '<div class="vs-orb-view" aria-hidden="true"></div><span class="vs-orb-label"></span>'
      : '<img class="vs-orb-view" src="/static/agent.png" alt="" draggable="false"><span class="vs-orb-label"></span>';
    if (live) this.mountLive();
    this.update();
  }

  disconnectedCallback() {
    this._agent?.unmount();
    this._agent = null;
    this._built = false;
  }

  async mountLive() {
    try {
      const { mountStrands } = await import("/static/strands.js");
      if (!this.isConnected || this._agent) return;
      this._agent = mountStrands(this.querySelector(".vs-orb-view"), this.motion());
      this._onScheme = () => this._agent?.update(this.motion());
      darkScheme.addEventListener("change", this._onScheme);
    } catch (err) {
      console.warn("the live agent could not start; showing the still picture", err);
      this.querySelector(".vs-orb-view").outerHTML = '<img class="vs-orb-view" src="/static/agent.png" alt="">';
    }
  }

  motion() {
    const state = this.getAttribute("state") || "idle";
    // Live agents sit on the clinic-blue surfaces, so they are drawn for a dark background.
    return { ...(STATE_MOTION[state] || STATE_MOTION.idle), lightMode: false, intro: true, interactive: true, clickPulse: true };
  }

  attributeChangedCallback() { this.update(); }

  update() {
    const state = this.getAttribute("state") || "idle";
    const label = this.querySelector(".vs-orb-label");
    if (label) label.textContent = STATE_LABELS[state] || state;
    this.setAttribute("role", "img");
    this.setAttribute("aria-label", `virtual-surgeon: ${STATE_LABELS[state] || state}`);
    this._agent?.update(this.motion());
  }

  // Strands shows speech by itself while "listening" is on; with ElevenLabs the real audio level will
  // go to its `level` prop. Kept so callers don't need to know which agent is drawn.
  pulse() {}
}
customElements.define("vs-orb", VsOrb);

/* ---------- speaking with captions ---------- */
async function speakableSentences(text) {
  try {
    const r = await fetch("/api/voice/sentences", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
    });
    if (r.ok) return (await r.json()).sentences;
  } catch { /* fall back to the text as written */ }
  return text.split(/(?<=[.!?])\s+/).filter(Boolean);
}

function englishVoice() {
  const voices = speechSynthesis.getVoices();
  return voices.find((v) => v.lang === "en-GB" && v.localService) || voices.find((v) => v.lang.startsWith("en") && v.localService)
    || voices.find((v) => v.lang.startsWith("en")) || null;
}

// Reads sentences one at a time: the current one lights up, earlier ones dim, any can be replayed by a tap.
// Captions always run; the voice is optional, so nothing depends on sound.
class Narrator {
  constructor(captionsEl, orb, onDone) {
    this.el = captionsEl;
    this.orb = orb;
    this.onDone = onDone;
    this.sentences = [];
    this.index = -1;
    this.voiceOn = false;
    this.paused = false;
    this.closed = false;
    this.timer = null;
    this.current = null;  // what is speaking now (an utterance or a clip); events from anything else are ignored
    this.eleven = false;  // the server can read these sentences in the ElevenLabs voice (cached on this Mac)
    this.clips = new Map();  // sentence index -> Promise<Blob | null>
    this.audio = null;
  }

  // The ElevenLabs recording of sentence i, asked for once; null when it can't be had (the Mac's voice reads it).
  clip(i) {
    if (!this.clips.has(i) && this.sentences[i] !== undefined) {
      this.clips.set(i, fetch("/api/voice/app-line", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: this.sentences[i] }),
      }).then((r) => (r.ok ? r.blob() : null)).catch(() => null));
    }
    return this.clips.get(i);
  }

  async sayEleven(i, sentence) {
    const token = {};
    this.current = token;
    const blob = await this.clip(i);
    if (this.current !== token || this.closed) return;  // stopped, paused or moved on while it loaded
    this.clip(i + 1);  // the next sentence is ready when this one ends
    if (!blob) { this.eleven = false; this.sayLocal(sentence); return; }
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    this.audio = audio;
    this.current = audio;
    const ended = () => { URL.revokeObjectURL(url); if (this.current === audio && !this.paused) this.next(); };
    audio.onended = ended;
    audio.onerror = ended;
    audio.play().catch(() => { URL.revokeObjectURL(url); if (this.current === audio) this.sayLocal(sentence); });
  }

  sayLocal(sentence) {
    if (!("speechSynthesis" in window)) { this.timer = setTimeout(() => this.next(), this.readingTime(sentence)); return; }
    const u = new SpeechSynthesisUtterance(sentence);
    const voice = englishVoice();
    if (voice) u.voice = voice;
    u.lang = voice?.lang || "en-GB";
    u.rate = 0.96;
    u.onboundary = (e) => { if (e.name === "word") this.orb.pulse(); };
    // Chrome fires onend (or onerror) when speech is cancelled, so a stale utterance must not move on.
    u.onend = () => { if (this.current === u && !this.paused) this.next(); };
    u.onerror = () => { if (this.current === u && !this.paused) this.timer = setTimeout(() => this.next(), this.readingTime(sentence)); };
    this.current = u;
    speechSynthesis.speak(u);
  }

  load(sentences) {
    this.sentences = sentences;
    this.el.replaceChildren(...sentences.map((s, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "caption";
      b.textContent = s;
      b.onclick = () => this.goto(i);
      return b;
    }));
  }

  goto(i) {
    if (this.closed) return;
    this.stop();
    this.paused = false;
    this.index = i;
    this.show();
    this.say();
  }

  show() {
    [...this.el.children].forEach((b, i) => {
      b.classList.toggle("now", i === this.index);
      b.classList.toggle("done", i < this.index);
      b.classList.toggle("later", i > this.index);
      if (i === this.index) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
    });
    this.el.children[this.index]?.scrollIntoView({ block: "nearest", behavior: reduceMotion.matches ? "auto" : "smooth" });
  }

  say() {
    const sentence = this.sentences[this.index];
    if (this.closed) return;
    if (sentence === undefined) { this.finish(); return; }
    this.orb.setAttribute("state", "speaking");
    if (this.voiceOn && this.eleven) {
      this.sayEleven(this.index, sentence);
    } else if (this.voiceOn) {
      this.sayLocal(sentence);
    } else {
      // No voice: captions advance at a calm reading pace, and the orb breathes with them.
      const words = sentence.split(/\s+/).length;
      for (let w = 0; w < words; w++) setTimeout(() => !this.paused && this.orb.pulse(0.5), w * 260);
      this.timer = setTimeout(() => this.next(), this.readingTime(sentence));
    }
  }

  readingTime(sentence) { return Math.max(2200, sentence.split(/\s+/).length * 330); }

  next() {
    if (this.closed) return;
    if (this.index >= this.sentences.length - 1) { this.finish(); return; }
    this.index += 1;
    this.show();
    this.say();
  }

  pause() {
    this.paused = true;
    this.stop();
    this.orb.setAttribute("state", "paused");
  }

  resume() {
    if (this.index >= this.sentences.length) return;
    this.paused = false;
    this.say();
  }

  stop() {
    clearTimeout(this.timer);
    this.current = null;
    if (this.audio) { this.audio.pause(); this.audio = null; }
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  }

  // For good: leaving the intro must silence it even if the browser reports a cancelled sentence late.
  close() {
    this.closed = true;
    this.stop();
  }

  finish() {
    this.stop();
    this.index = this.sentences.length;
    this.show();
    this.orb.setAttribute("state", "idle");
    this.onDone?.();
  }
}

/* ---------- the first-launch intro ---------- */
// A copy of application/intro.py, used only if /api/intro can't be reached.
const INTRO = [
  "Hello. I'm virtual-surgeon, an AI recovery assistant.",
  "I'm not your surgeon, and I don't replace them.",
  "I never diagnose, I never change your medicines, and I can't check bone healing, implants or nerves.",
  "I can explain your medical reports in plain words, guide the exercises your surgeon or physiotherapist prescribed, and measure how your joint moves over time.",
  "If something you tell me sounds urgent, I'll say so straight away and tell you who to contact.",
  "Let's start with your reports: a discharge letter, a radiology report, or a physio sheet.",
];

function introElement() { return document.getElementById("intro"); }

// The agent's state is written beside it ("Speaking", "Paused"...), so it never has to be read off the animation.
function showIntroState(el, orb) {
  const state = orb.getAttribute("state") || "idle";
  el.dataset.state = state;
  el.querySelector("#intro-state").textContent = STATE_LABELS[state] || state;
}

async function openIntro() {
  const el = introElement();
  if (!el || !el.hidden) return;
  el.hidden = false;
  document.body.classList.add("intro-open");
  const orb = el.querySelector("vs-orb");
  el._stateWatch?.disconnect();
  el._stateWatch = new MutationObserver(() => showIntroState(el, orb));
  el._stateWatch.observe(orb, { attributes: true, attributeFilter: ["state"] });
  showIntroState(el, orb);
  const narrator = new Narrator(el.querySelector(".captions"), orb, () => el.classList.add("finished"));
  el._narrator = narrator;
  let intro = { sentences: await speakableSentences(INTRO.join(" ")), voice: null };
  try {
    const r = await fetch("/api/intro");
    if (r.ok) intro = await r.json();  // the server's sentences are the only ones it will speak in the outside voice
  } catch { /* the copy above and the Mac's voice */ }
  narrator.eleven = Boolean(intro.voice);
  narrator.load(intro.sentences);
  el.querySelector("#intro-primary").focus({ preventScroll: true });
  setTimeout(() => narrator.goto(0), reduceMotion.matches ? 0 : 600);
}

async function closeIntro(then) {
  const el = introElement();
  if (!el || el.hidden) return;
  el._narrator?.close();
  el._narrator = null;
  fetch("/api/profile/intro-seen", { method: "POST" }).catch(() => {});
  const done = () => {
    el.hidden = true;
    el._stateWatch?.disconnect();
    el.classList.remove("finished", "leaving");
    document.body.classList.remove("intro-open");
    then?.();
  };
  if (reduceMotion.matches) { done(); return; }
  el.classList.add("leaving");
  setTimeout(done, 320);
}

function wireIntro() {
  const el = introElement();
  if (!el) return;
  const voiceBtn = el.querySelector("#intro-voice");
  const pauseBtn = el.querySelector("#intro-pause");
  voiceBtn.onclick = () => {
    const n = el._narrator;
    if (!n) return;
    n.voiceOn = !n.voiceOn;
    voiceBtn.setAttribute("aria-pressed", String(n.voiceOn));
    voiceBtn.querySelector("span").textContent = n.voiceOn ? "Voice on" : "Voice off";
    n.goto(Math.max(0, Math.min(n.index, n.sentences.length - 1)));  // a press is the gesture the browser needs to speak
  };
  pauseBtn.onclick = () => {
    const n = el._narrator;
    if (!n) return;
    if (n.paused) { n.resume(); pauseBtn.querySelector("span").textContent = "Pause"; }
    else { n.pause(); pauseBtn.querySelector("span").textContent = "Play"; }
  };
  el.querySelector("#intro-skip").onclick = () => closeIntro(() => { location.hash = "#/home"; });
  el.querySelector("#intro-later").onclick = () => closeIntro(() => { location.hash = "#/home"; });
  el.querySelector("#intro-primary").onclick = () => closeIntro(() => {
    location.hash = "#/records";
    document.getElementById("records-add")?.click();
  });
  el.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); closeIntro(() => { location.hash = "#/home"; }); }
    if (e.key === " " && !(e.target instanceof HTMLButtonElement)) { e.preventDefault(); pauseBtn.click(); }
  });
}

/* ---------- page transitions and motion pausing ---------- */
function transition(swap) {
  if (!document.startViewTransition || reduceMotion.matches || document.hidden) { swap(); return; }
  document.startViewTransition(swap);
}

document.addEventListener("visibilitychange", () => {
  document.body.classList.toggle("motion-paused", document.hidden);
  if (document.hidden) introElement()?._narrator?.pause();
});

/* ---------- start ---------- */
wireIntro();
window.journey = { transition, openIntro, closeIntro, speakableSentences };


// The intro ("#/intro") is the one full-screen layer; the landing site lives at "/" (frontend/, React).
function syncOverlays() {
  if (location.hash.startsWith("#/intro")) openIntro();
}
window.addEventListener("hashchange", syncOverlays);
syncOverlays();
