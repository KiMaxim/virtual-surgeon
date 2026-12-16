const $ = (id) => document.getElementById(id);
const INTRO = "Ask me about your operation, a symptom or a worry. I can't check bone healing, the implants or your nerves through a chat, and I'll tell you when to contact your doctor.";

/* ---------- elbow dial ---------- */
const CX = 120, CY = 118, R = 92, HOLD_R = 108;
function pt(deg, r = R) {
  const a = (deg * Math.PI) / 180;
  return [CX + r * Math.cos(a), CY - r * Math.sin(a)];
}
function sector(fromDeg, toDeg, r) {
  const [x1, y1] = pt(fromDeg, r), [x2, y2] = pt(toDeg, r);
  const large = Math.abs(toDeg - fromDeg) > 180 ? 1 : 0;
  const sweep = toDeg > fromDeg ? 0 : 1;
  return `M${CX},${CY} L${x1.toFixed(1)},${y1.toFixed(1)} A${r},${r} 0 ${large} ${sweep} ${x2.toFixed(1)},${y2.toFixed(1)} Z`;
}
function arc(fromDeg, toDeg, r) {
  const [x1, y1] = pt(fromDeg, r), [x2, y2] = pt(toDeg, r);
  const large = Math.abs(toDeg - fromDeg) > 180 ? 1 : 0;
  const sweep = toDeg > fromDeg ? 0 : 1;
  return `M${x1.toFixed(1)},${y1.toFixed(1)} A${r},${r} 0 ${large} ${sweep} ${x2.toFixed(1)},${y2.toFixed(1)}`;
}
// The outer arc fills while the arm is held still; full = the reading is captured.
$("hold-track").setAttribute("d", arc(180, 0, HOLD_R));
$("hold-fill").setAttribute("d", arc(180, 0, HOLD_R));
function drawDial(angle, target) {
  // Upper arm points left (180°). The forearm sits at 180° − interior angle; straight = pointing right.
  const tgtDir = 180 - target;
  const [tx, ty] = pt(tgtDir, 96);
  $("dial-target").setAttribute("x2", tx.toFixed(1));
  $("dial-target").setAttribute("y2", ty.toFixed(1));
  if (angle == null) {
    $("dial").classList.add("idle");
    $("dial-wedge").setAttribute("d", "");
    $("dial-arc").setAttribute("d", "");
    return;
  }
  $("dial").classList.remove("idle");
  const foreDir = 180 - angle;
  const [fx, fy] = pt(foreDir, 90);
  $("dial-forearm").setAttribute("x2", fx.toFixed(1));
  $("dial-forearm").setAttribute("y2", fy.toFixed(1));
  $("dial-arc").setAttribute("d", arc(180, foreDir, 30));
  $("dial-wedge").setAttribute("d", foreDir > tgtDir ? sector(foreDir, tgtDir, 70) : "");
}

/* ---------- capture cue: the dial pulses and a short chime plays ---------- */
let audio = null;
let soundOn = true;
try { soundOn = localStorage.getItem("chime") !== "off"; } catch {}
function unlockAudio() {
  // Browsers only allow sound after the page has been clicked or typed into once.
  try {
    audio = audio || new AudioContext();
    if (audio.state === "suspended") audio.resume();
  } catch {}
}
document.addEventListener("pointerdown", unlockAudio);
document.addEventListener("keydown", unlockAudio);
function chime() {
  if (!soundOn || !audio || audio.state !== "running") return;
  const t = audio.currentTime;
  [[659.25, 0], [987.77, 0.13]].forEach(([freq, delay]) => {
    const osc = audio.createOscillator(), gain = audio.createGain();
    osc.type = "sine";
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, t + delay);
    gain.gain.exponentialRampToValueAtTime(0.12, t + delay + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + delay + 0.5);
    osc.connect(gain).connect(audio.destination);
    osc.start(t + delay);
    osc.stop(t + delay + 0.55);
  });
}
function renderSound() {
  $("sound").textContent = soundOn ? "Chime: on" : "Chime: off";
  $("sound").setAttribute("aria-pressed", String(soundOn));
}
$("sound").onclick = () => {
  soundOn = !soundOn;
  try { localStorage.setItem("chime", soundOn ? "on" : "off"); } catch {}
  renderSound();
};
renderSound();

const CUE_STEP_DEG = 1;      // a new cue only when the best improves by at least this much
const CUE_GAP_MS = 3000;
const CAPTURED_TEXT_MS = 5000;
let cuedBest = undefined;    // undefined until the first state arrives (no cue on page load)
let lastCueAt = 0, capturedUntil = 0;
function maybeCue(best) {
  if (best == null) { cuedBest = null; return; }
  if (cuedBest === undefined) { cuedBest = best; return; }
  if (cuedBest != null && best - cuedBest < CUE_STEP_DEG) return;
  cuedBest = best;
  const now = Date.now();
  if (now - lastCueAt < CUE_GAP_MS) return;
  lastCueAt = now;
  capturedUntil = now + CAPTURED_TEXT_MS;
  const dial = $("dial");
  dial.classList.remove("captured");
  void dial.getBoundingClientRect();  // restart the animation
  dial.classList.add("captured");
  setTimeout(() => dial.classList.remove("captured"), 950);
  chime();
}

/* ---------- camera on/off ---------- */
// The server only runs the camera while this page is showing the stream.
let cameraWanted = true;
function setStream(on) {
  $("video").src = on ? `/video?t=${Date.now()}` : "data:,";
}
// The camera runs only while the Measure page is on screen (the server releases it when nobody pulls frames).
function syncCamera() {
  setStream(cameraWanted && page === "measure" && !document.hidden);
}
$("camera-toggle").onclick = () => {
  cameraWanted = !cameraWanted;
  syncCamera();
};
document.addEventListener("visibilitychange", syncCamera);

/* ---------- live state ---------- */
const fmt = (v, d = 0) => (v == null ? "–" : v.toFixed(d));
function dateLabel(iso) {
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
let lastState = null;
let savedBest = null;  // the session best this page last saved
let armed = null;      // { key, until }: a destructive key waiting for its second press
const ARM_MS = 4000;

function unsavedBest(s) {
  if (!s || s.best == null || s.best === savedBest) return false;
  const savedNow = s.arm === "operated" && s.last && Math.abs(s.last.angle - s.best) < 0.05;
  return !savedNow;
}
function isArmed(key) {
  return armed && armed.key === key && Date.now() < armed.until;
}
function setLabel(id, text) {
  $(id).firstChild.textContent = text;
}

function render(s) {
  lastState = s;
  const chosen = s.operated_side;
  const healthy = s.arm === "healthy";
  $("side-left").setAttribute("aria-pressed", String(chosen === "left"));
  $("side-right").setAttribute("aria-pressed", String(chosen === "right"));
  $("side-picker").classList.toggle("needs-choice", !chosen);
  $("arm-label").textContent = chosen ? `Measuring your ${s.arm} arm (${s.side})` : "Which arm was operated?";

  $("camera-toggle").textContent = cameraWanted ? "Turn camera off" : "Turn camera on";
  if (s.camera_error && cameraWanted) {
    $("camera-error").hidden = false;
    $("camera-error-text").textContent = s.camera_error;
  } else {
    $("camera-error").hidden = true;
  }
  const off = !s.camera_on && !s.camera_error;
  $("camera-off").hidden = !off;
  $("camera-off-text").textContent = cameraWanted ? "Starting the camera…" : "The camera is off. Your readings and the chat still work.";

  const issue = s.camera_on && s.issues && s.issues.length ? s.issues[0] : null;
  $("hint").hidden = !issue;
  $("hint").textContent = issue || "";
  document.body.dataset.view = !chosen || !s.camera_on ? "idle" : issue ? "hint" : s.angle != null ? "ok" : "idle";

  if (s.angle != null && s.camera_on) {
    $("left").innerHTML = `${fmt(s.deficit)}°<small>left to straight</small>`;
    $("angle-line").innerHTML = `Elbow at <strong>${fmt(s.angle)}°</strong>, target ${fmt(s.target)}°`;
  } else {
    $("left").innerHTML = `–<small>left to straight</small>`;
    $("angle-line").textContent = issue ? "Waiting for a clear view of your arm." : "Measuring…";
  }
  drawDial(s.angle, s.target);

  // Healthy-arm mode sets the personal "straight", so it must never look like a normal save.
  $("reading").classList.toggle("healthy", healthy);
  $("mode-chip").hidden = !healthy;

  $("hold-fill").style.strokeDashoffset = String(100 - Math.round((s.hold_progress || 0) * 100));
  maybeCue(s.best);
  const captured = s.best != null && Date.now() < capturedUntil;
  $("best-line").classList.toggle("captured", captured);
  if (captured) {
    $("best-line").innerHTML = `Got it: <strong>${fmt(s.best, 1)}°</strong>. You can relax your arm. ` +
      (healthy ? "Press S to set your straight." : "Press S to save.");
  } else {
    $("best-line").innerHTML = s.best != null
      ? `Session best <strong>${fmt(s.best, 1)}°</strong>, ${fmt(s.best_deficit, 1)}° left`
      : "Session best appears once you hold still for half a second.";
  }

  $("save").disabled = s.best == null;
  setLabel("save", healthy ? (s.best != null ? `Set my straight to ${fmt(s.best)}°` : "Set my straight") : "Save reading");
  const best = fmt(s.best);
  setLabel("toggle", isArmed("h") ? `Press H again: unsaved ${best}° will be lost`
    : healthy ? "Back to operated arm" : "Measure healthy arm");
  setLabel("reset", isArmed("r") ? `Press R again to clear ${best}°` : "Clear session best");
  $("toggle").classList.toggle("armed", isArmed("h"));
  $("reset").classList.toggle("armed", isArmed("r"));

  $("last-line").textContent = s.last ? `Last saved ${dateLabel(s.last.date)}: ${fmt(s.last.deficit, 1)}° left` : "No saved readings yet.";
  $("status").textContent = s.status || "";
  setPhotoButtons();
}

/* ---------- app connection ---------- */
let offline = false;
function setOffline(on) {
  offline = on;
  document.body.classList.toggle("offline", on);
  $("offline").hidden = !on;
  if (on) {
    $("save").disabled = true;
    $("left").innerHTML = `–<small>left to straight</small>`;
    $("hint").hidden = true;
    document.body.dataset.view = "idle";
  }
}

// Each app start has its own version; a page loaded from an earlier start runs old code.
let appVersion = null;
function checkVersion(v) {
  if (!v) return;
  if (appVersion === null) appVersion = v;
  else if (v !== appVersion) $("stale").hidden = false;
}

// Failure text that says which request broke and how, so it can be matched with the terminal log.
async function failure(r, what) {
  const data = await r.json().catch(() => ({}));
  const detail = typeof data.detail === "string" ? data.detail : r.statusText;
  const url = new URL(r.url);
  return r.status >= 500 || r.status === 404
    ? `${what}: ${detail} (error ${r.status} from ${url.pathname}). The terminal where the app runs shows the details.`
    : detail;
}

async function poll() {
  try {
    const r = await fetch("/api/state");
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const s = await r.json();
    checkVersion(s.app_version);
    if (offline) setOffline(false);
    render(s);
  } catch {
    if (!offline) setOffline(true);
  }
  setTimeout(poll, 120);
}

function note(text, error = false) {
  $("action-note").textContent = text;
  $("action-note").classList.toggle("error", error);
}

async function act(path, init = { method: "POST" }) {
  let r;
  try {
    r = await fetch(path, init);
  } catch {
    note("Couldn't reach the app, so nothing changed. Is it still running in the terminal?", true);
    return null;
  }
  if (!r.ok) {
    note(await failure(r, "Nothing changed"), true);
    return null;
  }
  const s = await r.json();
  note("");
  render(s);
  if (path === "/api/save") loadHistory();
  return s;
}

async function save() {
  const s = lastState;
  if (!s || s.best == null || offline) return;
  if (s.arm === "healthy" && !confirm(
    `Set your personal straight from ${fmt(s.target)}° to ${fmt(s.best)}°?\n\n` +
    "Every future reading of your operated arm will be measured against it.")) return;
  const after = await act("/api/save");
  if (after) savedBest = after.best;
}

// Clearing or switching arms throws away the session best; ask for a second press if it isn't saved.
function guarded(key, path) {
  if (unsavedBest(lastState) && !isArmed(key)) {
    armed = { key, until: Date.now() + ARM_MS };
    render(lastState);
    return;
  }
  armed = null;
  act(path);
}

$("save").onclick = save;
$("toggle").onclick = () => guarded("h", "/api/toggle-arm");
$("reset").onclick = () => guarded("r", "/api/reset");
async function chooseSide(side) {
  const current = lastState && lastState.operated_side;
  if (current && current !== side &&
      !confirm(`Change the operated arm to your ${side} arm? Readings you already saved keep the arm they were taken on.`)) return;
  act("/api/operated-side", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ side }),
  });
}
$("side-left").onclick = () => chooseSide("left");
$("side-right").onclick = () => chooseSide("right");

document.addEventListener("keydown", (e) => {
  if (page !== "measure") return;
  if ((e.target instanceof Element && e.target.closest("textarea, input")) || e.metaKey || e.ctrlKey || e.altKey || e.repeat) return;
  const key = e.key.toLowerCase();
  if (key === "s") save();
  else if (key === "h") guarded("h", "/api/toggle-arm");
  else if (key === "r") guarded("r", "/api/reset");
});

// Higher on the chart = fewer degrees left (better).
function drawSpark(path, ds, w, h) {
  if (ds.length < 2) { path.setAttribute("d", ""); return; }
  const max = Math.max(...ds), min = Math.min(...ds), span = max - min || 1;
  const step = w / (ds.length - 1);
  path.setAttribute("d", ds.map((d, i) => `${i ? "L" : "M"}${(i * step).toFixed(1)},${(2 + ((d - min) / span) * (h - 4)).toFixed(1)}`).join(" "));
}

let readings = [];  // saved elbow readings, oldest first
async function loadHistory() {
  let rows;
  try {
    rows = await (await fetch("/api/history")).json();
  } catch {
    return;  // the offline note already explains it; the sparkline keeps its last shape
  }
  readings = rows;
  if (rows.length < 2) { $("spark-path").setAttribute("d", ""); return; }
  const ds = rows.map((r) => r.deficit);
  drawSpark($("spark-path"), ds, 180, 28);
  const change = ds[0] - ds[ds.length - 1];
  const trend = change > 0 ? `${change.toFixed(1)}° better since your first reading` : change < 0 ? `${(-change).toFixed(1)}° stiffer since your first reading` : "No change since your first reading";
  $("spark").setAttribute("aria-label", trend);
  $("spark").setAttribute("role", "img");
  $("last-line").title = trend;
}

/* ---------- chat ---------- */
const log = $("chat-log");
function escapeHtml(t) {
  return t.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function toHtml(text) {
  return text.trim().split(/\n{2,}/).map((p) =>
    `<p>${escapeHtml(p).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\n/g, "<br>")}</p>`).join("");
}
function addMsg(role, text, extra = "") {
  const el = document.createElement("div");
  el.className = `msg ${role} ${extra}`.trim();
  el.innerHTML = toHtml(text);
  log.appendChild(el);
  log.scrollTop = log.scrollHeight;
  return el;
}
function addNote(text) {
  const el = document.createElement("div");
  el.className = "msg note";
  el.textContent = text;
  log.appendChild(el);
  log.scrollTop = log.scrollHeight;
}

// An urgent safety message stays pinned above the chat until the patient says they're acting on it,
// and the assistant's reply after it is captioned so the warning reads first.
function showUrgent(text) {
  $("urgent-text").textContent = text;
  $("urgent").hidden = false;
}
$("urgent-ack").onclick = () => {
  $("urgent").hidden = true;
  $("chat-input").focus();
};
function addReplyCaption() {
  const el = document.createElement("div");
  el.className = "reply-caption";
  el.textContent = "The assistant's reply. The urgent message comes first.";
  log.appendChild(el);
}

/* ---------- photos: camera snapshot or upload -> camera observer -> chat ---------- */
let photoBusy = false;
function setPhotoButtons() {
  const cameraOn = !!(lastState && lastState.camera_on);
  $("take-photo").disabled = photoBusy || busy;
  $("upload-photo").disabled = photoBusy || busy;
  $("records-add").disabled = photoBusy;
  $("capture-shoot").disabled = photoBusy || busy || !cameraOn;
  $("capture-shoot").textContent = cameraOn ? "Take photo" : "Starting the camera…";
}

function para(className, text) {
  const el = document.createElement("p");
  el.className = className;
  el.textContent = text;
  return el;
}
function photoMedia(url, alt) {
  if (!url) {
    const gone = document.createElement("div");
    gone.className = "no-photo";
    gone.textContent = "Photo deleted";
    return gone;
  }
  const img = document.createElement("img");
  img.src = url;
  img.alt = alt;
  return img;
}
// "Delete photo" removes the image file; whatever was written about it stays.
function deleteButton(photoId, media, question) {
  const del = document.createElement("button");
  del.className = "btn obs-delete";
  del.type = "button";
  del.textContent = "Delete photo";
  del.onclick = async () => {
    if (!confirm(question)) return;
    try {
      const r = await fetch(`/api/photos/${photoId}`, { method: "DELETE" });
      if (!r.ok) throw new Error();
      media.replaceWith(photoMedia(null));
      del.remove();
    } catch {
      addNote("Couldn't delete the photo. Is the app still running in the terminal?");
    }
  };
  return del;
}

function observationCard(obs) {
  const el = document.createElement("div");
  el.className = "msg observation";
  const media = photoMedia(obs.photo_url, "Your photo");
  const body = document.createElement("div");
  body.append(
    para("obs-label", "Camera analysis of your photo (a model's description, it may be wrong)"),
    para("obs-summary", obs.summary),
  );
  if (obs.status === "described") body.appendChild(para("obs-limits", `A photo can't show: ${obs.cannot_assess.join(", ")}.`));
  if (obs.photo_id) body.appendChild(deleteButton(obs.photo_id, media, "Delete this photo from your Mac? The written description stays in your log."));
  el.append(media, body);
  log.appendChild(el);
  log.scrollTop = log.scrollHeight;
  return el;
}

// Ask the chat to do something with the model; the reply streams in like any other.
function askChat(request, thinking) {
  if (busy || !ws || ws.readyState !== WebSocket.OPEN) {
    addNote(busy ? "Wait for the current answer to finish, then try again." : "The chat isn't connected right now. Try again once it reconnects.");
    return false;
  }
  if (thinking) {
    const t = document.createElement("div");
    t.className = "msg assistant thinking";
    t.textContent = thinking;
    log.appendChild(t);
    log.scrollTop = log.scrollHeight;
  }
  busy = true;
  $("send").disabled = true;
  setPhotoButtons();
  ws.send(JSON.stringify(request));
  return true;
}

function labelled(text, control) {
  const label = document.createElement("label");
  label.append(text, control);
  return label;
}
function smallButton(text, onclick, primary = false) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = primary ? "btn primary" : "btn";
  b.textContent = text;
  b.onclick = onclick;
  return b;
}

// A record added from the chat: a small card; checking the text and the explanation live in Records.
function recordCard(rec) {
  const isXray = rec.kind === "xray";
  const el = document.createElement("div");
  el.className = "msg record compact";
  const body = document.createElement("div");
  const name = rec.file_name ? `${rec.file_name}${rec.pages > 1 ? `, page ${rec.page_no} of ${rec.pages}` : ""}` : isXray ? "X-ray" : "Document";
  const go = document.createElement("a");
  go.href = "#/records";
  go.textContent = isXray ? "Open in Records" : "Check the text in Records";
  go.onclick = () => openFiles.add(rec.upload_id || `record-${rec.id}`);
  body.append(para("obs-label", isXray ? "X-ray saved" : "Document saved"), para("obs-summary", name), go);
  el.append(photoMedia(rec.photo_url, isXray ? "Your X-ray" : "Your document"), body);
  log.appendChild(el);
  log.scrollTop = log.scrollHeight;
  return el;
}

async function analysePhoto(send) {
  if (photoBusy || busy) return;
  photoBusy = true;
  setPhotoButtons();
  const pending = document.createElement("div");
  pending.className = "msg observation pending";
  pending.textContent = "Looking at your photo… this takes up to 20 seconds.";
  log.appendChild(pending);
  log.scrollTop = log.scrollHeight;
  try {
    const r = await send();
    pending.remove();
    if (!r.ok) {
      addNote(await failure(r, "Couldn't analyse that photo"));
      return;
    }
    const data = await r.json();
    photoBusy = false;
    if (data.record) {
      recordCard(data.record);
      askChat({ type: "record", id: data.record.id, action: "add" }, null);
      if (data.record.kind === "document") askDetailsInChat();
    } else {
      const obs = data.observation;
      observationCard(obs);
      askChat({ type: "observation", id: obs.id }, obs.status === "described" ? "Thinking about what the photo shows…" : null);
    }
  } catch {
    pending.remove();
    addNote("Couldn't reach the app. Is it still running in the terminal?");
  } finally {
    photoBusy = false;
    setPhotoButtons();
  }
}
// Taking a photo: a live preview in its own window, so the camera is on only while the patient frames the shot.
function closeCapture() {
  $("capture-video").src = "data:,";
  if ($("capture-dialog").open) $("capture-dialog").close();
}
$("take-photo").onclick = () => {
  $("capture-video").src = `/video?t=${Date.now()}`;
  $("capture-dialog").showModal();
  setPhotoButtons();
};
$("capture-cancel").onclick = closeCapture;
$("capture-dialog").addEventListener("close", () => { $("capture-video").src = "data:,"; });
$("capture-shoot").onclick = () => {
  closeCapture();  // the capture request itself keeps the camera on until it has its frames
  analysePhoto(() => fetch("/api/images/capture", { method: "POST" }));
};
$("upload-photo").onclick = () => $("photo-file").click();
$("photo-file").onchange = (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  if (files.length) uploadFiles(files, true);
};

// Any files (PDF, Word, photos, HEIC...), one after another. Every page lands in Records; in the chat the pages show
// as cards and the consultant hears about the first one now (the rest reach it through the shared record).
async function uploadFiles(files, inChat) {
  if (photoBusy || (inChat && busy)) return;  // the chat is busy only for the chat's own upload
  photoBusy = true;
  setPhotoButtons();
  const progress = $("upload-progress");
  if (!inChat) progress.replaceChildren();
  let announced = false;
  try {
    for (const file of files) {
      const row = para("rec-status", `Reading ${file.name}…`);
      if (inChat) { row.className = "msg observation pending"; log.appendChild(row); log.scrollTop = log.scrollHeight; }
      else progress.appendChild(document.createElement("li")).appendChild(row);
      let data;
      try {
        const r = await fetch("/api/records/upload", {
          method: "POST",
          headers: { "Content-Type": file.type || "application/octet-stream", "X-File-Name": encodeURIComponent(file.name) },
          body: file,
        });
        if (!r.ok) throw new Error(r.status === 413 ? `${file.name} is too large (40 MB at most).` : `${file.name}: ${await failure(r, "Couldn't read it")}`);
        data = await r.json();
      } catch (err) {
        row.className = inChat ? "msg note" : "rec-status error";
        row.textContent = err.message === "Failed to fetch" ? "Couldn't reach the app. Is it still running in the terminal?" : err.message;
        continue;
      }
      if (inChat) row.remove();
      else {
        row.parentElement.remove();
        const first = data.intakes.find((i) => i.record);
        openFiles.add(first ? first.record.upload_id || `record-${first.record.id}` : `photo-${data.intakes[0].observation.id}`);
      }
      for (const intake of data.intakes) {
        const obs = intake.observation;
        if (obs && obs.safety && obs.safety.length) showUrgent(obs.summary);  // visual warning signs only
        if (!inChat) continue;
        if (intake.record) recordCard(intake.record);
        else observationCard(obs);
        if (!announced) {
          announced = true;
          askChat(intake.record ? { type: "record", id: intake.record.id, action: "add" } : { type: "observation", id: obs.id },
            obs && obs.status === "described" ? "Thinking about what the photo shows…" : null);
        }
      }
      if (!inChat) await loadRecords();
    }
  } finally {
    photoBusy = false;
    setPhotoButtons();
  }
}

/* ---------- my records ---------- */
let records = [];
const openFiles = new Set();  // which files are unfolded; kept across reloads of the list
const editing = new Set();    // record ids whose text is open for editing after it was saved

const shortDate = (iso) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
const fileBadge = (name, fallback) => ((name && name.includes(".") ? name.split(".").pop() : fallback) || "file").slice(0, 4).toUpperCase();
const linkButton = (text, onclick) => {
  const b = smallButton(text, onclick);
  b.className = "link-btn";
  return b;
};

// Every uploaded file is one row; pages of a PDF stay together. Older records without a file are rows of their own.
function fileGroups(recs, photos) {
  const groups = new Map();
  for (const rec of recs) {
    const key = rec.upload_id || `record-${rec.id}`;
    if (!groups.has(key)) groups.set(key, { key, pages: [], photo: null });
    groups.get(key).pages.push(rec);
  }
  for (const obs of photos) groups.set(`photo-${obs.id}`, { key: `photo-${obs.id}`, pages: [], photo: obs });
  const added = (g) => (g.photo ? g.photo.created_at : g.pages[0].added_at);
  return [...groups.values()]
    .map((g) => ({ ...g, pages: g.pages.sort((a, b) => (a.page_no || 0) - (b.page_no || 0)) }))
    .sort((a, b) => added(b).localeCompare(added(a)));
}

// Records show their files in sections: by the day they were added, or by kind of file.
let groupBy = (() => { try { return localStorage.getItem("records-group") || "date"; } catch { return "date"; } })();
const KINDS = [
  ["pdf", "PDF documents"], ["word", "Word documents"], ["text", "Text files"], ["scan", "Scans and document photos"],
  ["xray", "X-rays"], ["photo", "Wound photos"],
];
function fileKind(g) {
  if (g.photo) return "photo";
  const first = g.pages[0];
  if (first.kind === "xray") return "xray";
  const ext = (first.file_name || "").split(".").pop().toLowerCase();
  if (ext === "pdf") return "pdf";
  if (["doc", "docx", "rtf", "odt"].includes(ext)) return "word";
  if (["txt", "md", "html", "htm"].includes(ext)) return "text";
  return "scan";
}
function dayHeading(iso) {
  const d = new Date(iso), today = new Date();
  const days = Math.round((new Date(today.toDateString()) - new Date(d.toDateString())) / 864e5);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
}
function fileSections(groups) {
  const sections = new Map();
  const added = (g) => (g.photo ? g.photo.created_at : g.pages[0].added_at);
  if (groupBy === "type") {
    for (const [kind, title] of KINDS) {
      const mine = groups.filter((g) => fileKind(g) === kind);
      if (mine.length) sections.set(title, mine);
    }
  } else {
    for (const g of groups) {
      const title = dayHeading(added(g));
      if (!sections.has(title)) sections.set(title, []);
      sections.get(title).push(g);
    }
  }
  return [...sections].map(([title, items]) => {
    const section = document.createElement("section");
    section.className = "file-section";
    const h = document.createElement("h2");
    h.textContent = title;
    const count = document.createElement("span");
    count.className = "file-count";
    count.textContent = String(items.length);
    h.appendChild(count);
    const ul = document.createElement("ul");
    ul.className = "file-list";
    ul.append(...items.map(fileRow));
    section.append(h, ul);
    return section;
  });
}
document.querySelectorAll(".group-by button").forEach((b) => {
  b.setAttribute("aria-pressed", String(b.dataset.group === groupBy));
  b.onclick = () => {
    groupBy = b.dataset.group;
    try { localStorage.setItem("records-group", groupBy); } catch { /* the choice just isn't remembered */ }
    document.querySelectorAll(".group-by button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    loadRecords();
  };
});

function fileRow(group) {
  const li = document.createElement("li");
  li.className = "file";
  const first = group.pages[0];
  const head = document.createElement("button");
  head.type = "button";
  head.className = "file-head";
  const isPhoto = !!group.photo;
  const name = isPhoto ? "Wound photo" : first.file_name || (first.kind === "xray" ? "X-ray" : "Document photo");
  const toCheck = group.pages.filter((r) => r.kind === "document" && !r.text_checked).length;
  const meta = [shortDate(isPhoto ? group.photo.created_at : first.added_at),
    group.pages.length > 1 ? `${group.pages.length} pages` : null].filter(Boolean).join(" · ");
  const badge = document.createElement("span");
  badge.className = "file-badge";
  badge.textContent = isPhoto ? "PHOTO" : first.kind === "xray" && !first.file_name ? "X-RAY" : fileBadge(first.file_name, "IMG");
  const title = document.createElement("span");
  title.className = "file-name";
  title.textContent = name;
  const info = document.createElement("span");
  info.className = "file-meta";
  info.textContent = meta;
  head.append(badge, title, info);
  if (toCheck) {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    chip.textContent = "Check text";
    head.appendChild(chip);
  }
  const body = document.createElement("div");
  body.className = "file-body";
  const open = openFiles.has(group.key);
  head.setAttribute("aria-expanded", String(open));
  body.hidden = !open;
  head.onclick = () => {
    const now = body.hidden;
    body.hidden = !now;
    head.setAttribute("aria-expanded", String(now));
    if (now) openFiles.add(group.key); else openFiles.delete(group.key);
    if (now && !body.childElementCount) fillFile(body, group);
  };
  if (open) fillFile(body, group);
  li.append(head, body);
  return li;
}

function fillFile(body, group) {
  if (group.photo) {
    const obs = group.photo;
    body.append(photoMedia(obs.photo_url, "Your photo"), para("page-text", obs.summary));
    return;
  }
  for (const rec of group.pages) body.appendChild(pageBlock(rec, group.pages.length > 1));
  const first = group.pages[0];
  if (first.file_url) {
    const a = document.createElement("a");
    a.href = first.file_url;
    a.target = "_blank";
    a.rel = "noopener";
    a.className = "file-original";
    a.textContent = "Open original";
    body.appendChild(a);
  }
}

// One page: its text to check (then compact, with Edit), or an X-ray with what the surgeon said.
function pageBlock(rec, numbered) {
  const box = document.createElement("div");
  box.className = "page-block";
  if (numbered) box.appendChild(para("page-no", `Page ${rec.page_no}`));
  const isXray = rec.kind === "xray";
  if (rec.photo_url) {  // the scan or photo beside its text (the page as the patient knows it)
    box.classList.add("with-image");
    const media = photoMedia(rec.photo_url, isXray ? "Your X-ray" : `Page ${rec.page_no || 1}`);
    box.appendChild(media);
  }
  const value = isXray ? rec.notes : rec.text;
  const saved = isXray ? !!rec.notes : rec.text_checked;
  if (!saved || editing.has(rec.id)) {
    box.appendChild(pageEditor(rec, isXray));
  } else {
    const text = para("page-text clamp", value);
    text.title = "Show all";
    text.onclick = () => text.classList.toggle("clamp");
    const actions = document.createElement("div");
    actions.className = "page-actions";
    const answer = document.createElement("div");
    answer.className = "answer";
    actions.appendChild(linkButton("Edit", () => { editing.add(rec.id); box.replaceWith(pageBlock(rec, numbered)); }));
    if (isXray) {
      actions.appendChild(linkButton("Questions for my surgeon", () => sideAnswer(rec, "questions", answer)));
    } else {
      actions.append(linkButton("Explain", () => sideAnswer(rec, "explain", answer)),
        linkButton("Medical facts", () => readFacts(rec.id, facts)));
    }
    const facts = document.createElement("div");
    facts.className = "facts";
    if (!isXray) factsFor(rec.id).then((list) => showFacts(facts, list));
    if (rec.explanation) answer.replaceChildren(toBlock(rec.explanation));
    box.append(text, actions, answer, facts);
  }
  return box;
}

function toBlock(text) {
  const d = document.createElement("div");
  d.className = "answer-text";
  d.innerHTML = toHtml(text);
  return d;
}

function pageEditor(rec, isXray) {
  const form = document.createElement("form");
  form.className = "page-edit";
  const area = document.createElement("textarea");
  area.value = isXray ? rec.notes : rec.text;
  area.placeholder = isXray ? "What did the surgeon or the report say about this X-ray?" : "";
  area.setAttribute("aria-label", isXray ? "What the surgeon said" : "Text of this page");
  if (!isXray) area.className = "doc-text";
  const date = document.createElement("input");
  date.type = "date";
  date.value = rec.record_date || "";
  date.setAttribute("aria-label", "Date on the paper");
  const status = para("rec-status", isXray ? "" : "Check it against the paper, then save.");
  const save = smallButton("Save", null, true);
  save.type = "submit";
  const row = document.createElement("div");
  row.className = "page-actions";
  row.append(save, date, status);
  form.append(area, row);
  form.onsubmit = async (e) => {
    e.preventDefault();
    status.className = "rec-status";
    status.textContent = "Saving…";
    try {
      const r = await fetch(`/api/records/${rec.id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ record_date: date.value || null, notes: isXray ? area.value : rec.notes,
          text: isXray ? "" : area.value, text_checked: !isXray }),
      });
      if (!r.ok) throw new Error(r.status === 422 ? "Check the date." : await failure(r, "Couldn't save"));
      editing.delete(rec.id);
      await loadRecords();
    } catch (err) {
      status.className = "rec-status error";
      status.textContent = err.message === "Failed to fetch" ? "Couldn't reach the app." : err.message;
    }
  };
  return form;
}

// An explanation or questions for the surgeon, shown under the page (never moves to the chat).
async function sideAnswer(rec, what, box) {
  box.replaceChildren(para("rec-status", "Thinking… about 20 seconds."));
  try {
    const r = await fetch(`/api/records/${rec.id}/${what}`, { method: "POST" });
    if (!r.ok) throw new Error(await failure(r, "No answer"));
    box.replaceChildren(toBlock((await r.json()).text));
  } catch (err) {
    box.replaceChildren(para("rec-status error", err.message === "Failed to fetch" ? "Couldn't reach the app." : err.message));
  }
}

async function loadRecords() {
  const list = $("records-list");
  factsCache = null;
  try {
    const [r, photos] = await Promise.all([
      fetch("/api/records"),
      fetch("/api/observations").then((x) => (x.ok ? x.json() : [])).catch(() => []),
    ]);
    if (!r.ok) throw new Error(await failure(r, "Couldn't load your records"));
    records = await r.json();
    const groups = fileGroups(records, photos);
    if (!openFiles.size) {  // nothing unfolded yet: open the first file that needs its text checked
      const waiting = groups.find((g) => g.pages.some((r) => r.kind === "document" && !r.text_checked));
      if (waiting) openFiles.add(waiting.key);
    }
    list.replaceChildren(...(groups.length ? fileSections(groups) : [para("muted", "No files yet. Add a PDF, a Word file or a photo.")]));
  } catch (err) {
    list.replaceChildren(para("rec-status error", err.message === "Failed to fetch" ? "Couldn't load your records. Is the app still running?" : err.message));
  }
  return records;
}
$("records-add").onclick = () => $("records-file").click();
$("records-file").onchange = (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  if (files.length) uploadFiles(files, false);
};

/* ---------- about you: details only the patient can give ---------- */
let profile = null;
async function loadProfile(force = false) {
  if (profile && !force) return profile;
  const r = await fetch("/api/profile");
  if (!r.ok) throw new Error(await failure(r, "Couldn't load your details"));
  profile = await r.json();
  return profile;
}

function longDate(iso) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
}

function detailsSummary(p) {
  const d = p.details;
  const parts = [];
  if (d.full_name) parts.push(d.full_name);
  if (d.surgery_date) parts.push(`surgery ${longDate(d.surgery_date)}`);
  if (d.activity) parts.push(d.activity);
  return para("details-summary", parts.join(" · ") || "Nothing filled in yet.");
}

// The form the patient fills in themselves. `onSaved(profile)` runs after a successful save.
function detailsForm(p, onSaved) {
  const d = p.details;
  const form = document.createElement("form");
  form.className = "rec-form details-form";
  const input = (type, value, extra = {}) => {
    const el = document.createElement("input");
    el.type = type;
    el.value = value || "";
    Object.assign(el, extra);
    return el;
  };
  const today = new Date().toISOString().slice(0, 10);
  const name = input("text", d.full_name, { autocomplete: "name", maxLength: 120 });
  const born = input("date", d.date_of_birth, { max: today, min: "1900-01-01" });
  const country = input("text", d.country, { autocomplete: "country-name", maxLength: 120 });
  const surgery = input("date", d.surgery_date, { max: today });
  const activity = input("text", d.activity, { maxLength: 120, placeholder: "For example: judo, competitive" });
  form.append(
    labelled("Your name", name), labelled("Date of birth", born), labelled("Country", country),
    labelled("Date of the operation", surgery), labelled("Sport or activity", activity),
  );
  const status = document.createElement("span");
  status.className = "rec-status";
  status.setAttribute("role", "status");
  const actions = document.createElement("div");
  actions.className = "rec-actions";
  const submit = smallButton("Save my details", null, true);
  submit.type = "submit";
  actions.append(submit, status);
  form.appendChild(actions);
  form.onsubmit = async (e) => {
    e.preventDefault();
    status.className = "rec-status";
    status.textContent = "Saving…";
    try {
      const r = await fetch("/api/profile/details", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: name.value, date_of_birth: born.value || null, country: country.value,
          surgery_date: surgery.value || null, activity: activity.value,
        }),
      });
      if (!r.ok) throw new Error(r.status === 422 ? "Check the dates and try again." : await failure(r, "Couldn't save"));
      profile = await r.json();
      status.textContent = "Saved.";
      onSaved(profile);
    } catch (err) {
      status.className = "rec-status error";
      status.textContent = err.message === "Failed to fetch" ? "Couldn't reach the app. Is it still running?" : err.message;
    }
  };
  return form;
}

async function renderDetails(editingDetails = false) {
  const box = $("details-body");
  try {
    const p = await loadProfile(true);
    if (editingDetails) {
      box.replaceChildren(detailsForm(p, () => renderDetails(false)));
    } else {
      const line = p.details_given ? detailsSummary(p) : para("details-summary muted", "Not filled in yet. The date of your operation helps most.");
      line.append(" ", linkButton(p.details_given ? "Edit" : "Add", () => renderDetails(true)));
      box.replaceChildren(line);
    }
  } catch (err) {
    box.replaceChildren(para("rec-status error", err.message === "Failed to fetch" ? "Couldn't reach the app. Is it still running?" : err.message));
  }
}

// After a report is uploaded in the chat: the general details come from the patient, once.
async function askDetailsInChat() {
  let p;
  try { p = await loadProfile(true); } catch { return; }
  if (p.details_given) return;
  const el = document.createElement("div");
  el.className = "msg record details-card";
  const body = document.createElement("div");
  body.append(
    para("obs-label", "About you"),
    para("obs-summary", "A few details about you. Everything is optional."),
    detailsForm(p, (saved) => body.replaceChildren(para("obs-label", "About you"), detailsSummary(saved))),
  );
  el.appendChild(body);
  log.appendChild(el);
  log.scrollTop = log.scrollHeight;
}

/* ---------- medical facts read from a report: the AI proposes, the patient decides ---------- */
const FACT_KINDS = {
  diagnosis: "Diagnosis", operation: "Operation", implant: "Implant", restriction: "Restriction",
  follow_up: "Follow-up", medicine: "Medicine", date: "Date", other: "Other",
};
let factsCache = null;
async function factsFor(recordId) {
  if (!factsCache) factsCache = fetch("/api/facts").then((r) => (r.ok ? r.json() : [])).catch(() => []);
  return (await factsCache).filter((f) => f.record_id === recordId);
}

async function readFacts(recordId, box) {
  box.replaceChildren(para("rec-status", "Reading the medical facts from your report… this takes about 20 seconds."));
  try {
    const r = await fetch(`/api/records/${recordId}/facts`, { method: "POST" });
    if (!r.ok) throw new Error(await failure(r, "Couldn't read the facts"));
    factsCache = null;
    showFacts(box, await factsFor(recordId));
  } catch (err) {
    box.replaceChildren(para("rec-status error", err.message === "Failed to fetch" ? "Couldn't reach the app. Is it still running?" : err.message));
  }
}

function showFacts(box, facts) {
  if (!facts.length) { box.replaceChildren(); return; }
  const head = document.createElement("h3");
  head.textContent = "Medical facts from this report";
  const list = document.createElement("ul");
  list.className = "fact-list";
  for (const f of facts) list.appendChild(factRow(f));
  box.replaceChildren(
    head,
    para("details-note", "Read by the AI. Check each one against the paper: only facts you confirm are used in your consultations."),
    list,
  );
}

function factRow(fact) {
  const li = document.createElement("li");
  li.className = `fact ${fact.status}`;
  const kind = para("fact-kind", FACT_KINDS[fact.kind] || "Other");
  const text = document.createElement("input");
  text.type = "text";
  text.value = fact.text;
  text.maxLength = 300;
  text.setAttribute("aria-label", `${FACT_KINDS[fact.kind] || "Fact"} from the report`);
  const state = para("rec-status", fact.status === "confirmed"
    ? (fact.source === "patient_reported" ? "Confirmed, in your words" : "Confirmed") : "Not checked yet");
  async function decide(status) {
    const body = { status };
    if (status === "confirmed" && text.value.trim() !== fact.text) body.text = text.value;
    state.className = "rec-status";
    state.textContent = "Saving…";
    try {
      const r = await fetch(`/api/facts/${fact.id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      if (!r.ok) throw new Error(await failure(r, "Couldn't save"));
      factsCache = null;
      const saved = await r.json();
      if (saved.status === "rejected") li.remove(); else li.replaceWith(factRow(saved));
    } catch (err) {
      state.className = "rec-status error";
      state.textContent = err.message === "Failed to fetch" ? "Couldn't reach the app. Is it still running?" : err.message;
    }
  }
  const actions = document.createElement("div");
  actions.className = "rec-actions";
  const confirmBtn = smallButton(fact.status === "confirmed" ? "Save change" : "Matches the paper", () => decide("confirmed"), fact.status !== "confirmed");
  if (fact.status === "confirmed") {
    confirmBtn.hidden = true;
    text.oninput = () => { confirmBtn.hidden = text.value.trim() === fact.text; };
  }
  actions.append(confirmBtn, smallButton("Remove", () => decide("rejected")), state);
  li.append(kind, text, actions);
  return li;
}

$("records-add").onclick = () => {
  location.hash = "#/chat";  // the photo's card and the explanation appear in the chat
  $("photo-file").click();
};

let ws = null, busy = false, current = null, currentText = "", afterSafety = false;
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws/chat`);
  ws.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    if (ev.type === "safety") {
      addMsg("safety", ev.text);
      showUrgent(ev.text);
      afterSafety = true;
    } else if (ev.type === "chunk") {
      if (!current) {
        if (afterSafety) addReplyCaption();
        current = addMsg("assistant", "");
        currentText = "";
      }
      currentText += ev.text;
      current.innerHTML = toHtml(currentText);
      log.scrollTop = log.scrollHeight;
    } else if (ev.type === "note") {
      addNote(ev.text);
    } else if (ev.type === "error") {
      addMsg("assistant", ev.text, "error");
    } else if (ev.type === "done") {
      document.querySelectorAll(".thinking").forEach((n) => n.remove());
      current = null; busy = false; afterSafety = false;
      $("send").disabled = false;
      setPhotoButtons();
      $("chat-input").focus();
    }
    if (ev.type !== "done") document.querySelectorAll(".thinking").forEach((n) => n.remove());
  };
  ws.onclose = () => {
    if (busy) { addMsg("assistant", "Lost the connection to the app while answering. Your message was saved.", "error"); busy = false; $("send").disabled = false; }
    setTimeout(connect, 1500);
  };
}

$("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = $("chat-input");
  const text = input.value.trim();
  if (!text || busy || !ws || ws.readyState !== WebSocket.OPEN) return;
  addMsg("user", text);
  updateStarters();
  const t = document.createElement("div");
  t.className = "msg assistant thinking";
  t.textContent = "Thinking… the first answer takes about ten seconds.";
  log.appendChild(t);
  log.scrollTop = log.scrollHeight;
  busy = true;
  $("send").disabled = true;
  ws.send(JSON.stringify({ text }));
  input.value = "";
  input.style.height = "";
});
$("chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("composer").requestSubmit(); }
});
$("chat-input").addEventListener("input", (e) => {
  e.target.style.height = "";
  e.target.style.height = `${e.target.scrollHeight}px`;
});

$("end-chat").onclick = async () => {
  if (busy) return;
  $("end-chat").disabled = true;
  addNote("Saving a summary of this chat to your log…");
  const { summary } = await (await fetch("/api/chat/end", { method: "POST" })).json();
  log.innerHTML = "";
  $("urgent").hidden = true;
  addMsg("assistant", INTRO, "intro");
  addNote(summary ? `Saved to your log:\n${summary}` : "Nothing to save from that chat.");
  $("end-chat").disabled = false;
  updateStarters();
};

// A fresh chat offers a few first questions; they go away once the patient has written something.
function updateStarters() {
  $("starters").hidden = !!log.querySelector(".msg.user");
}
$("starters").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  $("chat-input").value = b.textContent;
  $("composer").requestSubmit();
});

async function loadChat() {
  addMsg("assistant", INTRO, "intro");
  const msgs = await (await fetch("/api/chat/messages")).json();
  let prev = null, lastSafety = null;
  for (const m of msgs) {
    if (m.role === "assistant" && prev === "safety") addReplyCaption();
    if (m.role === "observation" || m.role === "record") {
      if (m.observation) observationCard(m.observation);
      else if (m.record) recordCard(m.record);
      else addNote(m.content);
      prev = m.role;
      continue;
    }
    addMsg(m.role, m.content);
    if (m.role === "safety") lastSafety = m.content;
    prev = m.role;
  }
  if (lastSafety) showUrgent(lastSafety);
  updateStarters();
}

/* ---------- pages ---------- */
const PAGES = ["home", "rehab", "measure", "chat", "records"];
const ALIASES = { rehabilitation: "rehab", today: "home", dashboard: "home", welcome: "home", consult: "chat", consultation: "chat", progress: "measure" };  // old and spoken names
let page = null;
function route() {
  const asked = (location.hash.match(/^#\/(\w+)/) || [])[1];
  if (asked === "intro") return;  // the intro overlay sits above whatever page is open
  const wanted = ALIASES[asked] || asked;
  const next = PAGES.includes(wanted) ? wanted : "home";
  if (next === page) return;
  const first = page === null;
  const swap = () => {
    page = next;
    document.body.dataset.page = next;
    for (const name of PAGES) $(`page-${name}`).hidden = name !== next;
    document.querySelectorAll(".rail ul a").forEach((a) => {
      if (a.dataset.page === next) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
  };
  if (first || !window.journey) swap(); else window.journey.transition(swap);
  syncCamera();
  if (next === "home") renderHome();
  if (next === "records") loadRecords();
  if (next === "rehab" && window.rehab) window.rehab.load();
  if (next === "chat") log.scrollTop = log.scrollHeight;
  if (!first) $(`page-${next}`).querySelector("h1").focus();  // screen readers hear where they landed
}
window.addEventListener("hashchange", route);

// Home: today's one next step, then the four modes with their live status.
/* ---------- dashboard: today's steps, pain, progress, what the papers say ---------- */
const isToday = (iso) => new Date(iso).toDateString() === new Date().toDateString();
const SVG_NS = "http://www.w3.org/2000/svg";
let checkinToday = null;

// The day as a short checklist; the first open step is the one main action.
function todaySteps({ checkin, program, sessions, docsToCheck, surgeryDate }) {
  const perDay = Math.max(1, ...program.map((i) => i.sessions_per_day || 1));
  const doneSessions = sessions.filter((x) => isToday(x.started_at) && x.pain_after != null).length;
  const steps = [];
  if (!$("urgent").hidden) steps.push({ text: "Read the urgent message", done: false, action: "Read the message", href: "#/chat" });
  steps.push({ text: checkin ? `Pain logged: ${checkin.pain}/10` : "Log your pain", done: !!checkin, action: "Log your pain", href: "#pain-scale" });
  steps.push(program.length
    ? { text: `Exercises: ${Math.min(doneSessions, perDay)} of ${perDay} session${perDay === 1 ? "" : "s"}`, done: doneSessions >= perDay, action: "Start exercises", href: "#/rehab" }
    : { text: "Add your exercise program", done: false, action: "Add exercises", href: "#/rehab" });
  const measured = readings.some((r) => isToday(r.date));
  steps.push({ text: measured ? "Elbow measured" : "Measure your elbow", done: measured, action: "Measure your elbow", href: "#/measure" });
  if (docsToCheck) steps.push({ text: `Check ${docsToCheck} document${docsToCheck === 1 ? "" : "s"}`, done: false, action: "Check documents", href: "#/records" });
  if (!surgeryDate) steps.push({ text: "Add the date of your operation", done: false, action: "Add the date", href: "#about-you" });
  return steps;
}

function renderToday(steps) {
  const icon = (done) => {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 20 20");
    svg.setAttribute("aria-hidden", "true");
    svg.innerHTML = done ? '<circle cx="10" cy="10" r="8.5"/><path d="M6 10.5 8.8 13 14 7.5"/>' : '<circle cx="10" cy="10" r="8.5"/>';
    return svg;
  };
  $("today-list").replaceChildren(...steps.map((step) => {
    const li = document.createElement("li");
    li.className = step.done ? "done" : "";
    const label = document.createElement("span");
    label.textContent = step.text;
    li.append(icon(step.done), label);
    if (step.done) li.setAttribute("aria-label", `${step.text}, done`);
    return li;
  }));
  const next = steps.find((x) => !x.done);
  const action = $("next-action");
  action.textContent = next ? next.action : "Talk about how you're doing";
  action.href = next ? next.href : "#/chat";
  action.onclick = next && next.href.startsWith("#") && !next.href.startsWith("#/") ? (e) => {
    e.preventDefault();
    if (next.href === "#about-you") renderDetails(true);
    const target = document.querySelector(next.href);
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    (target.querySelector("button, input") || target).focus({ preventScroll: true });
  } : null;
  $("home-next").classList.toggle("alert", !$("urgent").hidden);
}

function renderCheckin(checkin, note = null) {
  checkinToday = checkin;
  for (const b of $("pain-scale").querySelectorAll("button")) {
    b.setAttribute("aria-pressed", String(!!checkin && Number(b.dataset.pain) === checkin.pain));
  }
  const status = $("checkin-status");
  status.className = note ? "checkin-status note" : "checkin-status";
  status.textContent = note || (checkin
    ? `Saved for today at ${new Date(checkin.at).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}. Tap again to change it.`
    : "Tap a number. Your consultant and coach see it.");
}
$("pain-scale").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-pain]");
  if (!b) return;
  try {
    const r = await fetch("/api/checkin", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pain: Number(b.dataset.pain) }) });
    if (!r.ok) throw new Error(await failure(r, "Couldn't save"));
    const data = await r.json();
    await renderHome();
    renderCheckin(data.today, data.note);  // after the refresh, so the severe-pain note stays on screen
  } catch (err) {
    $("checkin-status").textContent = err.message === "Failed to fetch" ? "Couldn't reach the app." : err.message;
  }
});

// Extension deficit per saved reading: one series, lower is better, a camera estimate (dashed line, as the
// design's certainty rule asks). Hover or focus shows the reading; a hidden table carries the same numbers.
function renderTrend() {
  const box = $("trend");
  const last = readings[readings.length - 1];
  $("progress-figure").textContent = last ? `${last.deficit.toFixed(0)}°` : "–";
  $("progress-status").textContent = last
    ? `short of straight on ${dateLabel(last.date)}. Camera estimate; lower is better.`
    : "No readings yet. A reading takes about a minute.";
  if (readings.length < 2) { box.replaceChildren(); return; }
  const w = Math.max(240, box.clientWidth || 480), h = 150, pad = { l: 34, r: 12, t: 10, b: 24 };
  const xs = readings.map((r) => new Date(r.date).getTime());
  const x0 = Math.min(...xs), x1 = Math.max(...xs) || x0 + 1;
  const top = Math.max(10, Math.ceil(Math.max(...readings.map((r) => r.deficit)) / 10) * 10);
  const X = (t) => pad.l + ((t - x0) / Math.max(1, x1 - x0)) * (w - pad.l - pad.r);
  const Y = (v) => pad.t + (1 - v / top) * (h - pad.t - pad.b);
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.setAttribute("width", String(w));
  svg.setAttribute("height", String(h));
  svg.setAttribute("role", "img");
  const change = readings[0].deficit - last.deficit;
  svg.setAttribute("aria-label", `Elbow readings over time: ${readings.length} readings, ${Math.abs(change).toFixed(0)}° ${change >= 0 ? "better" : "stiffer"} than the first.`);
  let inner = "";
  for (const v of [0, top / 2, top]) {
    inner += `<line class="grid" x1="${pad.l}" x2="${w - pad.r}" y1="${Y(v)}" y2="${Y(v)}"/><text class="axis" x="${pad.l - 6}" y="${Y(v) + 4}" text-anchor="end">${v}°</text>`;
  }
  inner += `<text class="axis" x="${pad.l}" y="${h - 6}">${dateLabel(readings[0].date)}</text><text class="axis" x="${w - pad.r}" y="${h - 6}" text-anchor="end">${dateLabel(last.date)}</text>`;
  inner += `<path class="line" d="${readings.map((r, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(r.deficit).toFixed(1)}`).join(" ")}"/>`;
  inner += readings.map((r, i) => `<circle class="dot" cx="${X(xs[i])}" cy="${Y(r.deficit)}" r="4"/>`).join("");
  inner += `<line class="cross" id="trend-cross" y1="${pad.t}" y2="${h - pad.b}" visibility="hidden"/>`;
  svg.innerHTML = inner;
  const tip = document.createElement("div");
  tip.className = "trend-tip";
  tip.hidden = true;
  const table = document.createElement("table");
  table.className = "visually-hidden";
  table.innerHTML = "<caption>Elbow readings</caption><tr><th>Date</th><th>Degrees short of straight</th></tr>" +
    readings.map((r) => `<tr><td>${dateLabel(r.date)}</td><td>${r.deficit.toFixed(1)}</td></tr>`).join("");
  const show = (clientX) => {
    const rect = svg.getBoundingClientRect();
    const px = ((clientX - rect.left) / rect.width) * w;
    let best = 0;
    xs.forEach((t, i) => { if (Math.abs(X(t) - px) < Math.abs(X(xs[best]) - px)) best = i; });
    const cross = svg.querySelector("#trend-cross");
    cross.setAttribute("x1", String(X(xs[best])));
    cross.setAttribute("x2", String(X(xs[best])));
    cross.setAttribute("visibility", "visible");
    tip.hidden = false;
    tip.textContent = `${dateLabel(readings[best].date)}: ${readings[best].deficit.toFixed(1)}° short`;
    tip.style.left = `${(X(xs[best]) / w) * 100}%`;
  };
  svg.addEventListener("pointermove", (e) => show(e.clientX));
  svg.addEventListener("pointerleave", () => { tip.hidden = true; svg.querySelector("#trend-cross").setAttribute("visibility", "hidden"); });
  box.replaceChildren(svg, tip, table);
}
new ResizeObserver(() => { if (page === "home") renderTrend(); }).observe($("trend"));

function renderPapers(facts) {
  const order = ["restriction", "follow_up", "operation", "implant", "diagnosis"];
  const shown = facts.filter((f) => order.includes(f.kind)).sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind)).slice(0, 6);
  const label = { restriction: "Don't", follow_up: "Next", operation: "Operation", implant: "Implant", diagnosis: "Injury" };
  $("papers-list").replaceChildren(...(shown.length ? shown.map((f) => {
    const li = document.createElement("li");
    const tag = document.createElement("span");
    tag.className = `paper-tag ${f.kind}`;
    tag.textContent = label[f.kind];
    li.append(tag, document.createTextNode(f.text));
    return li;
  }) : [para("muted", "Add your discharge letter in Records and confirm its facts. Restrictions and appointments show here.")]));
}

async function renderHome() {
  const p = await loadProfile(true).catch(() => null);
  const first = p && p.details.full_name ? p.details.full_name.split(" ")[0] : "";
  $("home-title").textContent = first ? `Hello, ${first}` : "Hello";
  const today = new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  const surgery = p && p.details.surgery_date;
  const day = surgery ? Math.round((new Date().setHours(0, 0, 0, 0) - new Date(`${surgery}T00:00:00`).getTime()) / 864e5) : null;
  $("home-sub").textContent = day != null && day >= 0 ? `Day ${day} after your operation · ${today}` : today;
  renderDetails();
  const json = (url, fallback) => fetch(url).then((r) => (r.ok ? r.json() : fallback)).catch(() => fallback);
  const [, recs, rehab, checkin, facts] = await Promise.all([
    loadHistory(), json("/api/records", []), json("/api/rehab", { program: [], recent: [] }), json("/api/checkin", { today: null }),
    json("/api/facts", []),
  ]);
  renderCheckin(checkin.today);
  renderToday(todaySteps({
    checkin: checkin.today, program: rehab.program || [], sessions: rehab.recent || [],
    docsToCheck: recs.filter((r) => r.kind === "document" && !r.text_checked).length, surgeryDate: surgery,
  }));
  renderTrend();
  renderPapers(facts.filter((f) => f.status === "confirmed"));
}
$("warn-toggle").onclick = () => {
  const panel = $("warn-panel");
  panel.hidden = !panel.hidden;
  $("warn-toggle").setAttribute("aria-expanded", String(!panel.hidden));
};

route();
poll();
loadProfile().catch(() => null);
loadHistory();
loadChat().then(connect);
