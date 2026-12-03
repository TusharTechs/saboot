// Saboot caller app: mic -> server (16 kHz PCM16) -> Gemini Live; agent audio (24 kHz PCM16) <- server.
// The UI shows the call as it happens: a voice orb (your level in teal, Saboot's in amber), progress through the
// stages, the systems being checked in parallel, live meters, the conversation, and the evidence ledger.
const $ = (id) => document.getElementById(id);
let ws = null, micCtx = null, micStream = null, playCtx = null, playAt = 0, sources = [];
let camStream = null, customerId = null;
let agentSpeaking = false, agentLi = null, callerLi = null;
let micLevel = 0, agentLevel = 0, callStart = 0, timerId = null, phase = "idle";
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

function code() {
  const fromUrl = new URLSearchParams(location.search).get("code");
  try {
    if (fromUrl) localStorage.setItem("saboot-code", fromUrl);
    return fromUrl || localStorage.getItem("saboot-code") || "";
  } catch { return fromUrl || ""; }
}
const setStatus = (t) => ($("status").textContent = t);
function setState(text, cls) {
  const s = $("state");
  s.textContent = text;
  s.className = "state" + (cls ? " " + cls : "");
  phase = cls || "idle";
}
function setMeter(id, text) {
  const el = $(id);
  if (el.textContent === text) return;
  el.textContent = text;
  el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump");
}

$("call").addEventListener("click", () => (ws ? hangUp() : start().catch((e) => { setStatus(`Couldn't start: ${e.message}`); hangUp(); })));

async function start() {
  resetUi();
  setState("Connecting…", "working");
  setStatus("Opening a Gemini Live session…");
  playCtx = new AudioContext({ sampleRate: 24000 });
  micStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  micCtx = new AudioContext();
  await micCtx.audioWorklet.addModule("/static/pcm-worklet.js");
  const src = micCtx.createMediaStreamSource(micStream);
  const node = new AudioWorkletNode(micCtx, "mic-processor");
  src.connect(node);

  const proto = location.protocol === "https:" ? "wss" : "ws";
  const from = $("from") ? $("from").value : "";
  ws = new WebSocket(`${proto}://${location.host}/ws/call?code=${encodeURIComponent(code())}${from ? "&from=" + from : ""}`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => {
    setState("Listening", "listening");
    setStatus("Live. Speak naturally; you can talk over Saboot at any time.");
    $("call").classList.add("live");
    $("call-label").textContent = "End call";
    $("call").setAttribute("aria-label", "End call");
    $("live-pill").classList.add("on");
    $("live-text").textContent = "Gemini Live · on call";
    step("identify");
    callStart = performance.now();
    timerId = setInterval(tick, 500);
  };
  ws.onclose = () => hangUp(true);
  ws.onmessage = (m) => (typeof m.data === "string" ? onEvent(JSON.parse(m.data)) : playPcm(m.data));
  node.port.onmessage = ({ data }) => {
    micLevel = Math.max(micLevel * 0.6, Math.min(1, data.level * 6));
    if (ws && ws.readyState === 1) ws.send(data.pcm);
  };
}

function hangUp(fromServer) {
  if (ws && !fromServer) try { ws.send(JSON.stringify({ type: "end" })); ws.close(); } catch {}
  ws = null;
  micStream?.getTracks().forEach((t) => t.stop());
  camStream?.getTracks().forEach((t) => t.stop());
  stopFrames();
  micCtx?.close(); playCtx?.close();
  micStream = micCtx = playCtx = camStream = null;
  $("camera").hidden = true;
  $("call").classList.remove("live");
  $("call-label").textContent = "Call support";
  $("call").setAttribute("aria-label", "Call support");
  $("live-pill").classList.remove("on");
  $("live-text").textContent = "Gemini Live · ready";
  $("speaking").hidden = true;
  clearInterval(timerId);
  if (callStart) setState("Call ended", "");
  micLevel = agentLevel = 0;
}

function tick() {
  const s = Math.floor((performance.now() - callStart) / 1000);
  $("timer").textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  if (agentSpeaking && playCtx && playCtx.currentTime > playAt + 0.15) { agentSpeaking = false; showSpeaking(false); }
}

// ---------- agent audio ----------
function playPcm(buf) {
  if (!playCtx) return;
  if (!agentSpeaking) {
    agentSpeaking = true;
    showSpeaking(true);
  }
  const i16 = new Int16Array(buf);
  const f32 = new Float32Array(i16.length);
  let e = 0;
  for (let i = 0; i < i16.length; i++) { f32[i] = i16[i] / 0x8000; e += f32[i] * f32[i]; }
  const level = Math.min(1, Math.sqrt(e / Math.max(1, f32.length)) * 5);
  const ab = playCtx.createBuffer(1, f32.length, 24000);
  ab.copyToChannel(f32, 0);
  const s = playCtx.createBufferSource();
  s.buffer = ab;
  s.connect(playCtx.destination);
  playAt = Math.max(playAt, playCtx.currentTime + 0.02);
  const delay = (playAt - playCtx.currentTime) * 1000;
  setTimeout(() => { agentLevel = Math.max(agentLevel, level); }, Math.max(0, delay));  // the orb moves with what you hear
  s.start(playAt);
  playAt += ab.duration;
  sources.push(s);
  s.onended = () => (sources = sources.filter((x) => x !== s));
}
function flushPlayback() {
  sources.forEach((s) => { try { s.stop(); } catch {} });
  sources = [];
  playAt = 0;
  agentLevel = 0;
}
function showSpeaking(on) {
  $("speaking").hidden = !on;
  if (!ws) return;
  if (on) setState("Saboot is speaking", "speaking");
  else if (phase === "speaking") setState("Listening", "listening");
}

// ---------- progress: stepper and systems ----------
const ORDER = ["identify", "check", "decide", "resolve"];
const STAGE_LABEL = { billing: "Billing", home_fix: "Home fix", dispatch: "Technician", outage: "Area outage", building: "Building fault", handoff: "Hand-off", close: "Resolved" };
function step(name) {
  const at = ORDER.indexOf(name);
  document.querySelectorAll("#stepper li").forEach((li, i) => {
    li.classList.toggle("done", i < at);
    li.classList.toggle("active", i === at);
  });
}
function onStage(stage) {
  setMeter("stage", stage.replace("_", " "));
  if (stage === "identify") return step("identify");
  if (stage === "diagnose") return step("check");
  if (stage === "close") return step("resolve");
  $("decide-label").textContent = STAGE_LABEL[stage] || "Decide";
  step("decide");
}
const SYS_FOR_TOOL = { check_line: "network", check_account: "billing", check_area_outage: "outage" };
function sys(name, state, note) {
  const el = document.querySelector(`.sys[data-sys="${name}"]`);
  if (!el) return;
  el.classList.remove("checking", "ok", "bad", "flash");
  void el.offsetWidth;
  el.classList.add(state);
  if (state !== "checking") el.classList.add("flash");
  if (note != null) el.querySelector("em").textContent = note;
}
function sysFromLedger(e) {
  const d = e.data || {};
  if (e.source === "network" && "port" in d) {
    const down = d.port === "down" || d.loss_of_signal;
    sys("network", down ? "bad" : "ok", down ? "line down · LOS" : `up · ${d.optical_power || "ok"}`);
    if (!down) document.querySelector('.sys[data-sys="neighbourhood"] em').textContent = "only if line is down";
  } else if (e.source === "billing") {
    const lp = d.last_payment || {};
    sys("billing", d.status === "active" ? "ok" : "bad", d.status === "active" ? "active" : lp.status === "processing" ? "payment processing" : d.status);
  } else if (e.source === "outage") {
    sys("outage", d.active ? "bad" : "ok", d.active ? `outage · fix ${d.eta || "?"}` : "no outage");
  } else if (e.source === "neighbourhood") {
    sys("neighbourhood", d.others_down >= 2 ? "bad" : "ok", `${d.others_down} of ${d.others} down`);
  }
}

// ---------- events ----------
function onEvent(ev) {
  switch (ev.type) {
    case "case": $("case").textContent = ev.case_id; break;
    case "transcript": addText(ev.role, ev.text); break;
    case "turn_complete": agentLi = callerLi = null; break;
    case "interrupted": flushPlayback(); agentSpeaking = false; agentLi = null; showSpeaking(false); break;
    case "ledger": addLedger(ev.entry); break;
    case "customer": showCustomer(ev.customer); break;
    case "tool_call": if (SYS_FOR_TOOL[ev.name]) { sys(SYS_FOR_TOOL[ev.name], "checking", "checking…"); if (phase !== "speaking") setState("Checking systems", "working"); } break;
    case "photo_request": openCamera(ev.reason); break;
    case "photo_status": showPhotoStatus("Reading the router lights…"); break;
    case "dispatch_requested": setStatus("A dispatcher is approving the technician visit…"); step("resolve"); break;
    case "handoff": setStatus("Handed to a LineOne specialist with the full case."); $("decide-label").textContent = "Hand-off"; break;
    case "language": setMeter("language", ev.language); break;
    // reply time is measured by the server: the end of the caller's speech (its noise gate, so a TV in the room
    // doesn't count as the caller) to the agent's first audio
    case "reply_time": setMeter("latency", `${ev.s.toFixed(2)} s`); break;
    case "stage": onStage(ev.stage); break;
    case "cost": {
      setMeter("cost", `₹${ev.inr.toFixed(2)}`);
      $("cost-rate").textContent = `₹${ev.inr_per_min.toFixed(2)} per min`;
      $("cost").title = `${ev.turns} model turns · ${Object.entries(ev.tokens).map(([k, v]) => `${k} ${v}`).join(" · ")}`;
      break;
    }
    case "notice": setStatus(ev.text); break;
    case "error": setStatus(ev.text); break;
  }
}

function addText(role, text) {
  $("convo-empty").hidden = true;
  if (role === "caller") agentLi = null; else callerLi = null;
  let li = role === "agent" ? agentLi : callerLi;
  if (!li) {
    li = document.createElement("li");
    li.className = role;
    const s = document.createElement("small");
    s.textContent = role === "agent" ? "Saboot" : "You";
    li.append(s, document.createElement("span"));
    $("transcript").append(li);
    if (role === "agent") agentLi = li; else callerLi = li;
  }
  li.querySelector("span").textContent += text;
  $("transcript").scrollTop = $("transcript").scrollHeight;
}

function showCustomer(c) {
  customerId = c.id;
  $("customer").textContent = c.name;
  $("cust-meta").textContent = `${c.locality} · ${c.id} · ${c.plan || ""}`.replace(/ · $/, "");
  $("cust-initials").textContent = c.name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  $("customer-card").hidden = false;
  step("check");
}

function addLedger(e) {
  $("ledger-empty").hidden = true;
  if (e.kind === "observation") sysFromLedger(e);
  if (e.kind === "action") step("resolve");
  const li = document.createElement("li");
  li.className = e.kind;
  const kind = document.createElement("span");
  kind.className = `kind k-${e.kind}`;
  kind.textContent = e.kind;
  const body = document.createElement("div");
  if (e.kind === "verdict" && e.data?.fault_class) {
    const h = document.createElement("div");
    h.className = "vhead";
    h.textContent = `${e.data.fault_class.replaceAll("_", " ")} · ${e.data.confidence}`;
    body.append(h);
  }
  const txt = document.createElement("div");
  txt.className = "txt";
  txt.textContent = e.kind === "verdict" && e.data?.next_step ? e.data.next_step : e.text;
  const src = document.createElement("div");
  src.className = "src";
  src.textContent = `${e.source || ""} · ${new Date(e.t).toLocaleTimeString()}`;
  body.append(txt, src);
  if (e.kind === "policy" && e.data?.passages?.length) {
    for (const p of e.data.passages.slice(0, 3)) {
      const c = document.createElement("span");
      c.className = "chip";
      c.textContent = p.cite;
      txt.append(c);
    }
    const more = document.createElement("details");
    const sum = document.createElement("summary");
    sum.textContent = `Sources (${e.data.backend})`;
    more.append(sum);
    for (const p of e.data.passages) {
      const q = document.createElement("p");
      q.className = "cite";
      const b = document.createElement("strong");
      b.textContent = `${p.cite} · ${p.title}`;
      q.append(b, document.createTextNode(" " + p.text.slice(0, 220) + (p.text.length > 220 ? "…" : "")));
      more.append(q);
    }
    body.append(more);
  }
  li.append(kind, body);
  $("ledger").append(li);
  $("ledger").scrollTop = $("ledger").scrollHeight;
  if (e.source === "camera") showPhotoStatus(`Router photo: ${e.text.replace("router photo: ", "")}`);
}

// ---------- the voice orb ----------
(function orb() {
  const cv = $("viz"), ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height, cx = W / 2, cy = H / 2;
  let t = 0;
  function ring(radius, level, color, phaseShift, wobble) {
    ctx.beginPath();
    const n = 96;
    for (let i = 0; i <= n; i++) {
      const a = (i / n) * Math.PI * 2;
      const r = radius + level * wobble * (0.55 + 0.45 * Math.sin(a * 6 + t * 3 + phaseShift)) + 2 * Math.sin(a * 3 - t * 1.4 + phaseShift);
      const x = cx + Math.cos(a) * r, y = cy + Math.sin(a) * r;
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    }
    ctx.strokeStyle = color;
    ctx.lineWidth = 3;
    ctx.stroke();
  }
  function frame() {
    t += reduceMotion ? 0 : 0.016;
    ctx.clearRect(0, 0, W, H);
    const live = !!ws;
    const g = ctx.createRadialGradient(cx, cy, 60, cx, cy, 210);
    const glow = live ? (agentLevel > micLevel ? "245,181,68" : "61,220,180") : "61,220,180";
    g.addColorStop(0, `rgba(${glow},${0.10 + 0.25 * Math.max(micLevel, agentLevel)})`);
    g.addColorStop(1, `rgba(${glow},0)`);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
    const breathe = live ? 0 : 0.18 + 0.12 * Math.sin(t * 1.6);
    ring(150, Math.max(micLevel, breathe), "rgba(61,220,180,.85)", 0, 34);
    ring(170, agentLevel, "rgba(245,181,68,.85)", 1.7, 40);
    ring(188, Math.max(micLevel, agentLevel) * 0.6 + breathe * 0.5, "rgba(255,255,255,.10)", 3.1, 22);
    micLevel *= 0.9; agentLevel *= 0.9;
    requestAnimationFrame(frame);
  }
  frame();
})();

// ---------- camera ----------
async function openCamera(reason) {
  $("camera").hidden = false;
  $("camera-reason").textContent = "Point the camera at your router's lights" + (reason ? ` (${reason})` : "") + ".";
  try {
    camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1280 } } });
    $("video").srcObject = camStream;
    await $("video").play();
    startFrames();
  } catch {
    $("camera-reason").textContent = "Camera not available: upload a photo of the router lights instead.";
  }
}
$("snap").addEventListener("click", () => {
  const v = $("video");
  if (!v.videoWidth) return;
  const c = document.createElement("canvas");
  c.width = v.videoWidth; c.height = v.videoHeight;
  c.getContext("2d").drawImage(v, 0, 0);
  sendPhoto(c.toDataURL("image/jpeg", 0.85));
});
$("upload").addEventListener("change", (e) => {
  const f = e.target.files[0];
  if (!f) return;
  const r = new FileReader();
  r.onload = () => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement("canvas");
      const s = Math.min(1, 1280 / img.width);
      c.width = img.width * s; c.height = img.height * s;
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      sendPhoto(c.toDataURL("image/jpeg", 0.85));
    };
    img.src = r.result;
  };
  r.readAsDataURL(f);
  e.target.value = "";
});
// Live video: while the camera is open, Gemini Live sees ~1 frame a second (small JPEGs), so the agent can talk about
// what it sees as the caller points the phone. The still photo is still what the ledger's evidence comes from.
let frameTimer = null;
function startFrames() {
  stopFrames();
  const c = document.createElement("canvas");
  frameTimer = setInterval(() => {
    const v = $("video");
    if (!ws || ws.readyState !== 1 || !v.videoWidth) return;
    const s = Math.min(1, 640 / v.videoWidth);
    c.width = Math.round(v.videoWidth * s); c.height = Math.round(v.videoHeight * s);
    c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
    ws.send(JSON.stringify({ type: "frame", data: c.toDataURL("image/jpeg", 0.6).split(",")[1] }));
  }, 1000);
}
function stopFrames() {
  if (frameTimer) clearInterval(frameTimer);
  frameTimer = null;
}
function sendPhoto(dataUrl) {
  stopFrames();
  if (!ws) return;
  ws.send(JSON.stringify({ type: "photo", data: dataUrl.split(",")[1] }));
  camStream?.getTracks().forEach((t) => t.stop());
  camStream = null;
  $("camera").hidden = true;
  showPhotoStatus("Photo sent…");
}
function showPhotoStatus(t) {
  $("photo-status").hidden = false;
  $("photo-status").textContent = t;
}

// ---------- demo controls ----------
for (const b of document.querySelectorAll("[data-sim]")) {
  b.addEventListener("click", async () => {
    if (!customerId) return setStatus("Identify a customer on the call first.");
    await fetch(`/api/sim/${customerId}/${b.dataset.sim}`, { method: "POST", headers: { "x-demo-code": code() } });
  });
}
for (const b of document.querySelectorAll("[data-setup]")) {  // set up the line before anyone is identified
  b.addEventListener("click", async () => {
    const r = await fetch(b.dataset.setup, { method: "POST", headers: { "x-demo-code": code() } });
    setStatus(r.ok ? `${b.textContent}: done.` : `${b.textContent}: failed (${r.status}).`);
  });
}
$("reset").addEventListener("click", async () => {
  await fetch("/api/reset", { method: "POST", headers: { "x-demo-code": code() } });
  setStatus("Demo data reset.");
});

function resetUi() {
  $("transcript").replaceChildren();
  $("ledger").replaceChildren();
  $("ledger-empty").hidden = false;
  $("convo-empty").hidden = false;
  $("customer-card").hidden = true;
  $("customer").textContent = $("cust-meta").textContent = "";
  for (const id of ["latency", "stage", "cost", "language"]) $(id).textContent = "–";
  $("cost-rate").textContent = "";
  $("case").textContent = "–";
  $("timer").textContent = "00:00";
  $("decide-label").textContent = "Decide";
  document.querySelectorAll(".sys").forEach((el) => { el.className = "sys"; el.querySelector("em").textContent = "–"; });
  document.querySelectorAll("#stepper li").forEach((li) => (li.className = ""));
  $("photo-status").hidden = true;
  agentLi = callerLi = null;
  customerId = null;
}
