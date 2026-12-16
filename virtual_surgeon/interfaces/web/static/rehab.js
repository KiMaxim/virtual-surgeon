// Rehabilitation, one step at a time: 1 your program → 2 before you start → 3 exercise → 4 done.
// The app decides (what is in the program, when a session stops); this page asks and shows. In step 3 the camera
// counts elbow reps or times an elbow hold (domain/elbow/exercise.py); everything else is counted by the patient.
// Uses the helpers from app.js ($, labelled, smallButton, failure, toHtml, showUrgent, chime, lastState).
(() => {
  const PART_LABELS = { fingers: "Fingers", hand: "Hand", wrist: "Wrist", forearm: "Forearm", elbow: "Elbow", shoulder: "Shoulder", other: "Other" };
  const SYMPTOMS = [
    ["sharp_pain", "Sharp or stabbing pain"],
    ["numbness", "New or worse numbness, tingling or weakness"],
    ["block_or_snap", "A hard block, a click or a snap"],
    ["swelling_or_wound", "New swelling or a change in the wound"],
  ];
  const WHO = { surgeon: "surgeon", physio: "physiotherapist" };
  const STEPS = ["program", "check", "exercise", "done"];
  let overview = null;
  let view = null;        // the step the patient chose to look at (program or check) while no session runs
  let finishing = null;   // {message, stopped} after a stop or the last set, until the final pain is given
  let setState = null;    // the set in progress in step 3 (see exerciseStep)
  let poller = null;

  const offline = (err) => (err.message === "Failed to fetch" ? "Couldn't reach the app. Is it still running?" : err.message);
  const el = (tag, className = "", text = "") => {
    const e = document.createElement(tag);
    if (className) e.className = className;
    if (text) e.textContent = text;
    return e;
  };
  const linkBtn = (text, onclick, extra = "") => {
    const b = el("button", `link-btn ${extra}`.trim(), text);
    b.type = "button";
    b.onclick = onclick;
    return b;
  };

  async function api(path, body, method = "POST") {
    const init = { method };
    if (body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body);
    }
    const r = await fetch(path, init);
    if (!r.ok) {
      const data = await r.clone().json().catch(() => ({}));
      if (r.status === 422 && Array.isArray(data.detail)) throw new Error("Check the numbers and dates, then try again.");
      throw new Error(await failure(r, "That didn't work"));
    }
    return r.json();
  }

  function numbers(item) {
    const parts = [];
    if (item.sets && item.reps) parts.push(`${item.sets} × ${item.reps}`);
    else if (item.sets) parts.push(`${item.sets} sets`);
    else if (item.reps) parts.push(`${item.reps} reps`);
    if (item.hold_seconds) parts.push(`hold ${item.hold_seconds} s`);
    if (item.sessions_per_day) parts.push(`${item.sessions_per_day}× a day`);
    if (item.pain_limit != null) parts.push(`stop above pain ${item.pain_limit}/10`);
    return parts.join(" · ");
  }

  // The same 0-10 scale as the dashboard's check-in: eleven targets, the chosen one in ink.
  function painInput(question, value = 0) {
    const field = el("fieldset", "pain-field");
    field.appendChild(el("legend", "", question));
    const scale = el("div", "pain-scale");
    let current = value;
    const buttons = Array.from({ length: 11 }, (_, i) => {
      const b = el("button", "", String(i));
      b.type = "button";
      b.setAttribute("aria-pressed", String(i === value));
      b.onclick = () => {
        current = i;
        for (const other of buttons) other.setAttribute("aria-pressed", String(other === b));
      };
      return b;
    });
    scale.append(...buttons);
    const ends = el("p", "scale-ends");
    ends.setAttribute("aria-hidden", "true");
    ends.innerHTML = "<span>No pain</span><span>Worst</span>";
    field.append(scale, ends);
    return { wrap: field, value: () => current };
  }

  function symptomBoxes() {
    const box = el("fieldset", "symptoms");
    box.appendChild(el("legend", "", "Anything of these right now?"));
    const inputs = SYMPTOMS.map(([id, text]) => {
      const label = el("label");
      const input = el("input");
      input.type = "checkbox";
      input.value = id;
      label.append(input, ` ${text}`);
      box.appendChild(label);
      return input;
    });
    return { box, value: () => inputs.filter((i) => i.checked).map((i) => i.value) };
  }

  const statusLine = () => {
    const s = el("p", "rec-status");
    s.setAttribute("role", "status");
    return s;
  };
  function stopNotice(text, urgent) {
    const n = el("p", urgent ? "session-alert urgent" : "session-alert", text);
    n.setAttribute("role", "alert");
    if (urgent) showUrgent(text);
    return n;
  }
  function footer(...buttons) {
    const f = el("div", "step-footer");
    f.append(...buttons);
    return f;
  }

  /* ---------- which step ---------- */
  function currentStep() {
    const s = overview.session;
    if (s.active && s.step && !finishing) return "exercise";
    if (s.active || finishing) return "done";
    if (view) return view;
    return overview.program.length && !overview.proposed.length ? "check" : "program";
  }

  function renderStepper(step) {
    const at = STEPS.indexOf(step);
    const running = overview.session.active;
    document.querySelectorAll("#rehab-steps li").forEach((li, i) => {
      li.classList.toggle("current", i === at);
      li.classList.toggle("passed", i < at);
      const b = li.querySelector("button");
      b.disabled = running || i > 1 || (i === 1 && !overview.program.length);
      if (i === at) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
      b.onclick = () => { view = STEPS[i]; finishing = null; render(); };
    });
  }

  function render() {
    const step = currentStep();
    renderStepper(step);
    if (step !== "exercise") { stopCamera(); clearInterval(poller); }
    const parts = step === "program" ? programStep() : step === "check" ? checkStep()
      : step === "exercise" ? exerciseStep(overview.session.step) : doneStep();
    $("rehab-stage").replaceChildren(...parts);
    renderRecent();
  }

  /* ---------- 1. your program ---------- */
  function exerciseCard(item, proposed) {
    const li = el("li", proposed ? "ex proposed" : "ex");
    li.append(el("h3", "", item.name), el("p", "ex-meta", [PART_LABELS[item.body_part] || item.body_part, numbers(item)].filter(Boolean).join(" · ")));
    if (item.instructions) li.appendChild(el("p", "ex-text", item.instructions));
    if (item.limits) li.appendChild(el("p", "ex-text", `Limits: ${item.limits}`));
    const status = statusLine();
    const actions = el("div", "rec-actions");
    if (proposed) {
      const part = el("select");
      part.setAttribute("aria-label", "Which part moves");
      for (const p of overview.body_parts) part.appendChild(new Option(PART_LABELS[p] || p, p));
      part.value = item.body_part;
      const who = el("select");
      who.append(new Option("Who prescribed it?", ""), new Option("My surgeon", "surgeon"), new Option("My physiotherapist", "physio"));
      const when = el("input");
      when.type = "date";
      when.max = new Date().toISOString().slice(0, 10);
      when.setAttribute("aria-label", "Date it was prescribed");
      actions.append(part, who, when, smallButton("Matches the paper", async () => {
        if (!who.value || !when.value) { status.textContent = "Choose who prescribed it and the date."; return; }
        try { await api(`/api/rehab/items/${item.id}/confirm`, { approved_by: who.value, approved_on: when.value, body_part: part.value }); await load(); }
        catch (err) { status.className = "rec-status error"; status.textContent = offline(err); }
      }));
    } else {
      const source = `${item.source === "confirmed_by_doc" ? "From your papers" : "Typed in by you"}, prescribed by your ${WHO[item.approved_by] || "doctor"}${item.approved_on ? ` on ${item.approved_on}` : ""}.`;
      li.appendChild(el("p", "ex-source", ["elbow", "shoulder"].includes(item.body_part) ? `${source} The camera counts it.` : source));
      actions.appendChild(linkBtn("Explain how to do it", () => askCoach({ type: "explain", item_id: item.id }, `How do I do “${item.name}”?`)));
    }
    actions.append(linkBtn("Remove", async () => {
      if (!proposed && !confirm(`Remove “${item.name}” from your program?`)) return;
      try { await api(`/api/rehab/items/${item.id}`, undefined, "DELETE"); await load(); }
      catch (err) { status.className = "rec-status error"; status.textContent = offline(err); }
    }, "quiet-link"), status);
    li.appendChild(actions);
    return li;
  }

  function programStep() {
    const parts = [el("h2", "", "Your program")];
    if (overview.proposed.length) {
      parts.push(el("p", "details-note", "Read from your papers. Check each one against the paper and say who prescribed it and when."));
      const ol = el("ol", "ex-list");
      ol.append(...overview.proposed.map((i) => exerciseCard(i, true)));
      parts.push(ol);
    }
    if (overview.program.length) {
      const ol = el("ol", "ex-list");
      ol.append(...overview.program.map((i) => exerciseCard(i, false)));
      parts.push(ol);
    } else if (!overview.proposed.length) {
      parts.push(el("p", "muted", "No exercises yet. Add the ones your surgeon or physiotherapist gave you."));
    }
    parts.push(addBlock());
    const next = smallButton("Next: before you start", () => { view = "check"; render(); }, true);
    next.disabled = !overview.program.length;
    parts.push(footer(next));
    return parts;
  }

  function addBlock() {
    const box = el("div", "add-block");
    box.appendChild(el("h3", "", "Add exercises"));
    const fromDoc = el("div", "rec-actions");
    const select = el("select");
    select.setAttribute("aria-label", "Checked document to read exercises from");
    const read = el("button", "btn", "Read the exercises");
    read.type = "button";
    read.disabled = true;
    const status = statusLine();
    fromDoc.append(select, read, status);
    fetch("/api/records").then((r) => (r.ok ? r.json() : [])).catch(() => []).then((docs) => {
      const checked = docs.filter((d) => d.kind === "document" && d.text_checked);
      select.replaceChildren(...(checked.length
        ? checked.map((d) => new Option(d.file_name ? `${d.file_name}${d.pages > 1 ? `, page ${d.page_no}` : ""}` : `Document ${d.id}`, String(d.id)))
        : [new Option("No checked documents in Records yet", "")]));
      read.disabled = !checked.length;
    });
    read.onclick = async () => {
      status.className = "rec-status";
      status.textContent = "Reading the exercises one by one… this can take up to a minute.";
      read.disabled = true;
      try {
        const r = await api("/api/rehab/extract", { record_id: Number(select.value) });
        status.textContent = r.proposed.length ? "" : "I found no exercises in this document.";
        await load();
      } catch (err) {
        status.className = "rec-status error";
        status.textContent = offline(err);
        read.disabled = false;
      }
    };
    const form = typeInForm();
    form.hidden = true;
    const toggle = linkBtn("Type it in yourself", () => {
      form.hidden = !form.hidden;
      toggle.setAttribute("aria-expanded", String(!form.hidden));
      if (!form.hidden) form.querySelector("input").focus();
    });
    toggle.setAttribute("aria-expanded", "false");
    box.append(el("p", "details-note", "From a prescription or physio sheet you checked in Records:"), fromDoc, toggle, form);
    return box;
  }

  function typeInForm() {
    const form = el("form", "rec-form ex-form");
    const text = (ph = "", max = 120) => { const i = el("input"); i.type = "text"; i.maxLength = max; i.placeholder = ph; return i; };
    const num = (min, max) => { const i = el("input"); i.type = "number"; i.min = String(min); i.max = String(max); return i; };
    const name = text("For example: elbow bends");
    const part = el("select");
    for (const p of overview.body_parts) part.appendChild(new Option(PART_LABELS[p] || p, p));
    const sets = num(1, 20), reps = num(1, 100), hold = num(1, 600), perDay = num(1, 12), painLimit = num(0, 10);
    const limits = text("For example: no forcing", 1000);
    const how = el("textarea");
    how.maxLength = 4000;
    how.placeholder = "How you were told to do it";
    const who = el("select");
    who.append(new Option("My surgeon", "surgeon"), new Option("My physiotherapist", "physio"));
    const when = el("input");
    when.type = "date";
    when.max = new Date().toISOString().slice(0, 10);
    const row = (...els) => { const d = el("div", "details-row"); d.append(...els); return d; };
    const status = statusLine();
    const add = smallButton("Add to my program", null);
    add.type = "submit";
    const actions = el("div", "rec-actions");
    actions.append(add, status);
    form.append(
      row(labelled("Exercise", name), labelled("Part", part)),
      row(labelled("Sets", sets), labelled("Reps", reps), labelled("Hold (s)", hold), labelled("Times a day", perDay)),
      labelled("How to do it", how),
      row(labelled("Limits", limits), labelled("Stop above pain (0–10)", painLimit)),
      row(labelled("Who prescribed it", who), labelled("When", when)),
      actions,
    );
    const n = (i) => (i.value === "" ? null : Number(i.value));
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (!name.value.trim() || !when.value) { status.className = "rec-status error"; status.textContent = "Give the exercise a name and the date it was prescribed."; return; }
      status.className = "rec-status";
      status.textContent = "Adding…";
      try {
        await api("/api/rehab/items", {
          name: name.value.trim(), body_part: part.value, instructions: how.value, sets: n(sets), reps: n(reps),
          hold_seconds: n(hold), sessions_per_day: n(perDay), limits: limits.value, pain_limit: n(painLimit),
          prescribed_by: who.value, approved_on: when.value,
        });
        await load();
      } catch (err) {
        status.className = "rec-status error";
        status.textContent = offline(err);
      }
    };
    return form;
  }

  /* ---------- 2. before you start ---------- */
  function checkStep() {
    const form = el("form", "rec-form session-form");
    const pain = painInput("How much pain right now?");
    const symptoms = symptomBoxes();
    const note = el("input");
    note.type = "text";
    note.maxLength = 300;
    note.placeholder = "Optional: anything new since last time?";
    const status = statusLine();
    const start = smallButton("Start the session", null, true);
    start.type = "submit";
    form.append(pain.wrap, symptoms.box, labelled("Note", note), footer(start, linkBtn("Back to the program", () => { view = "program"; render(); })), status);
    form.onsubmit = async (e) => {
      e.preventDefault();
      status.textContent = "Checking…";
      try {
        const r = await api("/api/rehab/session/start", { pain: pain.value(), symptoms: symptoms.value(), note: note.value });
        if (!r.allowed) {
          form.replaceWith(stopNotice(r.message, r.reason === "warning_sign"));
          return;
        }
        finishing = null;
        setState = null;
        await load();
      } catch (err) {
        status.className = "rec-status error";
        status.textContent = offline(err);
      }
    };
    const count = overview.program.length;
    return [el("h2", "", "Before you start"), el("p", "details-note", `${count} exercise${count === 1 ? "" : "s"} today. First, a quick check.`), form];
  }

  /* ---------- 3. exercise: the camera counts and times elbow exercises; the patient counts the rest ---------- */
  function exerciseStep(step) {
    const items = overview.program;
    const index = Math.max(0, items.findIndex((i) => i.id === step.item_id));
    const isHold = !!step.hold_seconds;
    const holds = isHold ? (step.reps || 1) : 0;
    const joint = step.body_part === "shoulder" ? "shoulder" : "elbow";
    const jointLabel = joint === "shoulder" ? "Arm raised to" : "Elbow at";
    const key = `${step.item_id}-${step.set_no}`;
    if (!setState || setState.key !== key) {
      setState = { key, phase: "ready", count: 0, holdsDone: 0, angles: [], camera: step.camera, manualHeld: 0 };
    }
    const head = el("div", "exercise-head");
    head.append(el("p", "step-meta", `Exercise ${index + 1} of ${items.length} · Set ${step.set_no} of ${step.sets}`), el("h2", "", step.item_name));
    head.appendChild(el("p", "exercise-target", isHold ? `Hold ${step.hold_seconds} s${holds > 1 ? `, ${holds} times` : ""}` : step.reps ? `${step.reps} reps` : "As prescribed"));
    if (step.instructions) head.appendChild(el("p", "step-instructions", step.instructions));

    const board = el("div", setState.camera ? "exercise-board" : "exercise-board manual");
    const readout = el("div", "readout");
    const big = el("p", "readout-figure");
    big.setAttribute("aria-live", "polite");
    const small = el("p", "readout-sub");
    const bar = el("div", "readout-bar");
    const fill = el("span");
    bar.appendChild(fill);
    const hint = el("p", "readout-hint");
    readout.append(big, small, bar, hint);
    if (setState.camera) {
      const cam = el("div", "exercise-camera");
      const img = el("img");
      img.id = "rehab-video";
      img.alt = "Live camera: your arm with the shoulder, elbow and wrist marked";
      img.src = `/video?t=${Date.now()}`;
      cam.appendChild(img);
      board.append(cam, readout);
    } else {
      board.appendChild(readout);
    }

    const draw = (snap = null) => {
      const s = setState;
      if (isHold) {
        const held = snap ? snap.held_s || 0 : s.manualHeld;
        big.textContent = `${Math.floor(held)} s`;
        small.textContent = `of ${step.hold_seconds} s${holds > 1 ? ` · hold ${Math.min(s.holdsDone + 1, holds)} of ${holds}` : ""}`;
        fill.style.width = `${Math.min(100, (held / step.hold_seconds) * 100)}%`;
      } else {
        const count = snap ? snap.reps || 0 : s.count;
        big.textContent = String(count);
        small.textContent = step.reps ? `of ${step.reps} reps` : "reps";
        fill.style.width = step.reps ? `${Math.min(100, (count / step.reps) * 100)}%` : "0%";
      }
      const reached = !isHold && step.reps && (snap ? snap.reps || 0 : s.count) >= step.reps;
      if (reached && !s.reachedNoted && s.phase === "running") {
        s.reachedNoted = true;
        if (typeof chime === "function") chime();
      }
      if (reached && s.phase === "running") {
        hint.textContent = `That's your ${step.reps} reps. Press "Done with this set" when you're ready.`;
      } else if (s.camera) {
        const issue = lastState && lastState.issues && lastState.issues[0];
        hint.textContent = s.phase !== "running"
          ? (joint === "shoulder" ? "Stand side-on, the operated arm towards the camera, your hip and hand in view." : "Stand side-on to the camera, the operated arm towards it.")
          : snap && !snap.seen ? (issue || "I can't see your arm.") : snap && snap.angle != null ? `${jointLabel} ${Math.round(snap.angle)}°` : "";
      } else {
        hint.textContent = s.phase !== "running" ? "" : isHold ? "Hold the position." : "Tap +1 after each rep.";
      }
    };

    const controls = el("div", "step-footer");
    const doneBtn = smallButton("Done with this set", () => finishSet(false), true);
    const plus = smallButton("+1", () => { setState.count += 1; draw(); });
    const minus = smallButton("−1", () => { setState.count = Math.max(0, setState.count - 1); draw(); });
    const stopSession = linkBtn("Stop the session", async () => {
      await stopTracking();
      try { const r = await api("/api/rehab/session/stop"); finishing = { message: r.message, stopped: true }; await load(); }
      catch (err) { hint.textContent = offline(err); }
    }, "quiet-link");
    const start = smallButton(setState.camera ? "Start with the camera" : isHold ? "Start the timer" : "Start counting", null, true);

    async function startHold() {
      if (setState.camera) {
        await api("/api/rehab/track/start", { mode: "hold", target: step.hold_seconds, joint });
        return;
      }
      setState.manualHeld = 0;
      const t0 = Date.now();
      clearInterval(setState.timer);
      setState.timer = setInterval(() => {
        setState.manualHeld = Math.min(step.hold_seconds, (Date.now() - t0) / 1000);
        draw();
        if (setState.manualHeld >= step.hold_seconds) { clearInterval(setState.timer); holdFinished(null); }
      }, 200);
    }
    function holdFinished(result) {
      setState.holdsDone += 1;
      if (result && result.angle_deg) setState.angles.push(result.angle_deg);
      if (typeof chime === "function") chime();
      if (setState.holdsDone >= holds) { finishSet(true); return; }
      small.textContent = "Relax for a moment…";
      setTimeout(() => { if (setState && setState.phase === "running") startHold().catch((err) => { hint.textContent = offline(err); }); }, 3000);
    }
    function poll() {
      clearInterval(poller);
      poller = setInterval(async () => {
        if (!setState || setState.phase !== "running") { clearInterval(poller); return; }
        let snap;
        try { snap = await api("/api/rehab/track", undefined, "GET"); } catch { return; }
        if (!snap.active) return;
        draw(snap);
        if (isHold && snap.done) {
          clearInterval(poller);
          holdFinished(await api("/api/rehab/track/stop"));
          if (setState && setState.phase === "running") setTimeout(poll, 3000);
        }
      }, 250);
    }
    start.onclick = async () => {
      setState.phase = "running";
      controls.replaceChildren(...(setState.camera || isHold ? [doneBtn] : [minus, plus, doneBtn]), stopSession);
      try {
        if (isHold) await startHold();
        else if (setState.camera) await api("/api/rehab/track/start", { mode: "reps", target: step.reps || null, joint });
      } catch (err) { hint.textContent = offline(err); }
      draw();
      if (setState.camera) poll();
    };

    // The set is over: the camera's count (or the patient's) becomes a proposal, confirmed with the pain score.
    async function finishSet(auto) {
      clearInterval(poller);
      clearInterval(setState.timer);
      let counted = isHold ? setState.holdsDone : setState.count;
      let angle = setState.angles.length ? setState.angles.reduce((a, b) => a + b, 0) / setState.angles.length : null;
      if (setState.camera && !auto) {
        const result = await stopTracking();
        if (result && result.active) {
          if (!isHold) { counted = result.reps || 0; angle = result.angle_deg; }
          else if (result.done) { counted += 1; angle = angle || result.angle_deg; }
        }
      }
      setState.phase = "confirm";
      stopCamera();
      $("rehab-stage").replaceChildren(head, confirmSet(counted, angle, isHold));
    }

    draw();
    controls.append(start, stopSession);
    return [head, board, controls];
  }

  function confirmSet(counted, angle, isHold) {
    const form = el("form", "rec-form session-form");
    const reps = el("input");
    reps.type = "number";
    reps.min = "0";
    reps.max = "200";
    reps.value = String(counted);
    const pain = painInput("Pain now");
    const symptoms = symptomBoxes();
    const status = statusLine();
    const save = smallButton("Save the set", null, true);
    save.type = "submit";
    const byCamera = !!(setState && setState.camera);
    form.append(
      labelled(`${isHold ? "Holds done" : "Reps done"} (${byCamera ? "counted by the camera; correct it if needed" : "counted by you"})`, reps),
      ...(angle ? [el("p", "details-note", `Camera estimate: about ${Math.round(angle)}°.`)] : []),
      pain.wrap, symptoms.box, footer(save), status,
    );
    form.onsubmit = async (e) => {
      e.preventDefault();
      status.textContent = "Saving…";
      try {
        const r = await api("/api/rehab/session/set", {
          reps: Number(reps.value) || 0, pain: pain.value(), symptoms: symptoms.value(),
          counted_by: byCamera ? "camera" : "patient", angle: angle ? Math.round(angle * 10) / 10 : null,
        });
        setState = null;
        if (r.stopped) finishing = { message: r.message, stopped: true };
        else if (r.finished) finishing = { message: "All sets are done. Well done.", stopped: false };
        await load();
      } catch (err) {
        status.className = "rec-status error";
        status.textContent = offline(err);
      }
    };
    const box = el("div", "confirm-set");
    box.append(el("h3", "", "How did that set go?"), form);
    return box;
  }

  async function stopTracking() {
    clearInterval(poller);
    try { return await api("/api/rehab/track/stop"); } catch { return null; }
  }
  function stopCamera() {
    const img = document.getElementById("rehab-video");
    if (img) img.src = "data:,";  // the server releases the camera once nobody pulls frames
  }

  /* ---------- 4. done ---------- */
  function doneStep() {
    const state = finishing || { message: "All sets are done. Well done.", stopped: false };
    const parts = [el("h2", "", state.stopped ? "Session stopped" : "Session done")];
    parts.push(state.stopped ? stopNotice(state.message, false) : el("p", "lead-line", state.message));
    if (!overview.session.active) {
      parts.push(footer(smallButton("Back to the start", () => { finishing = null; view = null; render(); }, true)));
      return parts;
    }
    const form = el("form", "rec-form session-form");
    const pain = painInput("How much pain now?");
    const status = statusLine();
    const save = smallButton("Finish", null, true);
    save.type = "submit";
    form.append(pain.wrap, footer(save), status);
    form.onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api("/api/rehab/session/finish", { pain: pain.value() });
        finishing = { message: state.stopped ? state.message : "Saved. See you next session.", stopped: state.stopped };
        await load();
      } catch (err) {
        status.className = "rec-status error";
        status.textContent = offline(err);
      }
    };
    parts.push(form);
    return parts;
  }

  function renderRecent() {
    const recent = overview.recent.filter((s) => s.pain_after != null || s.stop_reason);
    $("rehab-recent").replaceChildren(...(recent.length ? recent.slice().reverse().map((s) => {
      const when = new Date(s.started_at).toLocaleDateString(undefined, { day: "numeric", month: "short" });
      const how = s.completed ? "completed" : s.stop_reason === "patient" ? "stopped by you" : s.stop_reason ? "stopped for safety" : "not finished";
      return el("li", "", `${when}: ${how}; pain ${s.pain_before}/10 before${s.pain_after != null ? `, ${s.pain_after}/10 after` : ""}.`);
    }) : [el("p", "muted", "No sessions yet.")]));
  }

  /* ---------- the coach ---------- */
  let ws = null, asking = false, reply = null, replyText = "";
  const coachLog = $("coach-log");
  function coachMsg(role, text) {
    const m = el("div", `msg ${role}`);
    m.innerHTML = toHtml(text);
    coachLog.appendChild(m);
    coachLog.scrollTop = coachLog.scrollHeight;
    return m;
  }
  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws/rehab`);
    ws.onmessage = (e) => {
      const ev = JSON.parse(e.data);
      if (ev.type === "chunk") {
        if (!reply) { coachLog.querySelector(".pending")?.remove(); reply = coachMsg("assistant", ""); replyText = ""; }
        replyText += ev.text;
        reply.innerHTML = toHtml(replyText);
        coachLog.scrollTop = coachLog.scrollHeight;
      } else if (ev.type === "safety") {
        coachMsg("safety", ev.text);
        showUrgent(ev.text);
      } else if (ev.type === "error" || ev.type === "note") {
        coachMsg("note", ev.text);
      } else if (ev.type === "done") {
        coachLog.querySelector(".pending")?.remove();
        reply = null;
        asking = false;
        $("coach-send").disabled = false;
      }
    };
    ws.onclose = () => { ws = null; asking = false; $("coach-send").disabled = false; };
  }
  function askCoach(request, shown) {
    if (asking) return;
    $("coach-fold").open = true;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      if (!ws) connect();
      ws.addEventListener("open", () => askCoach(request, shown), { once: true });
      return;
    }
    asking = true;
    $("coach-send").disabled = true;
    coachMsg("user", shown);
    coachMsg("note pending", "Thinking… the first answer takes about 10 seconds.");
    ws.send(JSON.stringify(request));
    $("coach-fold").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  $("coach-form").onsubmit = (e) => {
    e.preventDefault();
    const text = $("coach-input").value.trim();
    if (!text) return;
    $("coach-input").value = "";
    askCoach({ text }, text);
  };
  $("coach-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("coach-form").requestSubmit(); }
  });

  /* ---------- loading ---------- */
  async function load() {
    try {
      overview = await api("/api/rehab", undefined, "GET");
    } catch (err) {
      $("rehab-stage").replaceChildren(el("p", "rec-status error", offline(err)));
      return;
    }
    if (!overview.session.active && !finishing) setState = null;
    render();
  }

  // Leaving the page mid-set releases the camera; the session itself stays and resumes at the same set.
  window.addEventListener("hashchange", () => {
    if (!location.hash.startsWith("#/rehab")) { stopCamera(); clearInterval(poller); }
  });
  window.rehab = { load };
  if (document.body.dataset.page === "rehab") load();  // app.js routed before this file loaded
})();
