// The call: talk with the consultant hands-free. Same conversation as the chat (saved there too), spoken one
// sentence at a time. Two voices: this Mac's own (default, nothing leaves the Mac; the patient types), or
// ElevenLabs once the patient ticks the consent box (the server holds the key and refuses without consent):
// "Speak" records a phrase for speech recognition and the replies are spoken by ElevenLabs. Any ElevenLabs
// failure falls back to the Mac's voice for that sentence. Urgent text appears at once, opaque, and is spoken first.
(() => {
  const $ = (id) => document.getElementById(id);
  const dialog = $("call-dialog");
  if (!dialog) return;
  const STATES = { listening: "Listening", thinking: "Thinking", speaking: "Speaking", recording: "Recording" };
  const NOTE_LOCAL = "Type what you would say; the answer is spoken out loud on this Mac.";
  const NOTE_ELEVEN = "Press Speak, say one thing, then press Stop. You can still type.";
  let ws = null;
  let closed = true;
  let voiceOn = true;
  let eleven = false;  // the patient's consent, mirrored from the server
  let elevenFailed = false;  // ElevenLabs refused once in this call: the rest uses the Mac's voice
  let queue = [];  // {text, audio: Promise<Blob|null>|null}
  let current = null;  // what is speaking now; end events from anything else are ignored
  let player = null;
  let recorder = null;
  let starting = false;  // the microphone is opening: a second press must not start a second recording

  function setState(state) {
    $("call-state").textContent = STATES[state] || state;
    dialog.dataset.state = state;
  }
  const note = (text) => { $("call-note").textContent = text; };

  function localVoice() {
    const voices = speechSynthesis.getVoices();
    return voices.find((v) => v.lang === "en-GB" && v.localService)
      || voices.find((v) => v.lang.startsWith("en") && v.localService) || null;
  }

  async function fetchSpeech(text) {
    try {
      const r = await fetch("/api/voice/speak", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
      });
      if (!r.ok) {
        elevenFailed = true;
        const body = await r.json().catch(() => ({}));
        note(`${body.detail || "ElevenLabs didn't answer."} Using this Mac's voice.`);
        return null;
      }
      return await r.blob();
    } catch {
      elevenFailed = true;
      note("ElevenLabs didn't answer. Using this Mac's voice.");
      return null;
    }
  }

  function finished(marker) {
    if (current !== marker) return;
    current = null;
    speakNext();
  }

  function speakLocal(text, marker) {
    if (!voiceOn || !("speechSynthesis" in window)) {
      setTimeout(() => finished(marker), Math.max(1600, text.split(/\s+/).length * 330));
      return;
    }
    const u = new SpeechSynthesisUtterance(text);
    const voice = localVoice();
    if (voice) u.voice = voice;
    u.lang = voice?.lang || "en-GB";
    u.rate = 0.96;
    u.onend = () => finished(marker);
    u.onerror = () => finished(marker);
    speechSynthesis.speak(u);
  }

  async function speakNext() {
    if (closed || current || !queue.length) return;
    const item = queue.shift();
    const marker = {};
    current = marker;
    $("call-caption").textContent = item.text;
    if (!item.audio || !voiceOn) { speakLocal(item.text, marker); return; }
    const blob = await item.audio;
    if (current !== marker) return;  // ended or muted while it loaded
    if (!blob) { speakLocal(item.text, marker); return; }
    const url = URL.createObjectURL(blob);
    player = new Audio(url);
    const done = () => { URL.revokeObjectURL(url); finished(marker); };
    player.onended = done;
    player.onerror = done;
    player.play().catch(() => { URL.revokeObjectURL(url); speakLocal(item.text, marker); });
  }

  function enqueue(text) {
    // ElevenLabs audio is requested at once, so the next sentence is ready when the current one ends
    queue.push({ text, audio: eleven && voiceOn && !elevenFailed ? fetchSpeech(text) : null });
    speakNext();
  }

  function silence() {
    current = null;
    queue = [];
    if (player) { player.pause(); player = null; }
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  }

  function onMessage(e) {
    const m = JSON.parse(e.data);
    if (m.type === "state") setState(m.state);
    else if (m.type === "heard") $("call-heard").textContent = `You: ${m.text}`;
    else if (m.type === "speak") enqueue(m.text);
    else if (m.type === "safety") { $("call-urgent").textContent = m.text; $("call-urgent").hidden = false; }
    else if (m.type === "error") note(m.text);
  }

  function showVoice(status) {
    eleven = Boolean(status.consent);
    $("call-consent").hidden = !status.available;
    $("call-elevenlabs").checked = eleven;
    $("call-mic").hidden = !eleven || !navigator.mediaDevices?.getUserMedia || !window.MediaRecorder;
    note(eleven ? NOTE_ELEVEN : NOTE_LOCAL);
  }

  async function loadVoice() {
    try {
      const r = await fetch("/api/voice/status");
      if (r.ok) showVoice(await r.json());
    } catch { /* the Mac's voice still works */ }
  }

  async function setConsent(on) {
    try {
      const r = await fetch("/api/voice/consent", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on }),
      });
      const body = await r.json();
      if (!r.ok) { note(body.detail || "Couldn't change the voice."); $("call-elevenlabs").checked = eleven; return; }
      showVoice(body);
    } catch {
      note("Couldn't reach the app. The voice is unchanged.");
      $("call-elevenlabs").checked = eleven;
    }
  }

  function stopMic() {
    if (recorder && recorder.state !== "inactive") recorder.stop();
  }

  async function startMic() {
    if (starting) return;
    starting = true;
    $("call-mic").disabled = true;
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      note("The microphone is blocked. Allow it for this page in the browser, or type your message.");
      return;
    } finally {
      starting = false;
      $("call-mic").disabled = false;
    }
    if (closed) { stream.getTracks().forEach((t) => t.stop()); return; }
    const chunks = [];
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());  // the browser's mic light goes off
      $("call-mic").textContent = "Speak";
      $("call-mic").setAttribute("aria-pressed", "false");
      const mime = recorder?.mimeType || "audio/webm";
      recorder = null;
      if (closed || !chunks.length || !ws || ws.readyState !== WebSocket.OPEN) return;
      const blob = new Blob(chunks, { type: mime });
      const data = await new Promise((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
        reader.readAsDataURL(blob);
      });
      $("call-urgent").hidden = true;
      ws.send(JSON.stringify({ type: "audio", data, mime }));
    };
    silence();  // the patient talks: stop speaking over them
    recorder.start();
    setState("recording");
    $("call-mic").textContent = "Stop";
    $("call-mic").setAttribute("aria-pressed", "true");
  }

  function open() {
    closed = false;
    elevenFailed = false;
    silence();
    $("call-urgent").hidden = true;
    $("call-heard").textContent = "";
    $("call-caption").textContent = "Hello. What would you like to talk about?";
    setState("listening");
    loadVoice();
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/call`);
    ws.onmessage = onMessage;
    ws.onclose = () => { if (!closed) note("The call was disconnected. End it and start again."); };
    dialog.showModal();
    $("call-input").focus();
  }

  function end() {
    closed = true;  // silences everything, even a sentence reported as ended late
    stopMic();
    silence();
    ws?.close();
    ws = null;
    if (dialog.open) dialog.close();
    if (typeof window.loadChat === "function") window.loadChat();  // the call's turns are in the chat too
  }

  $("start-call").addEventListener("click", open);
  $("call-end").addEventListener("click", end);
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); end(); });
  $("call-elevenlabs").addEventListener("change", (e) => setConsent(e.target.checked));
  $("call-mic").addEventListener("click", () => (recorder ? stopMic() : startMic()));
  $("call-voice").addEventListener("click", () => {
    voiceOn = !voiceOn;
    $("call-voice").setAttribute("aria-pressed", String(voiceOn));
    $("call-voice").textContent = voiceOn ? "Voice on" : "Voice off";
    if (!voiceOn) {
      const rest = queue;
      silence();
      queue = rest.map((item) => ({ text: item.text, audio: null }));  // keep the captions, without sound
      speakNext();
    }
  });
  $("call-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("call-input").value.trim();
    if (!text || !ws || ws.readyState !== WebSocket.OPEN) return;
    $("call-input").value = "";
    $("call-urgent").hidden = true;
    ws.send(JSON.stringify({ type: "text", text }));
  });
})();
