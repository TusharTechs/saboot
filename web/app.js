// Saboot caller app: mic -> server (16 kHz PCM16) -> Gemini Live; agent audio (24 kHz PCM16) <- server.
const $ = (id) => document.getElementById(id);
let ws = null, micCtx = null, micStream = null, playCtx = null, playAt = 0, sources = [];
let camStream = null, customerId = null;
let lastVoiceAt = 0, agentSpeaking = false, agentLi = null, callerLi = null;

function code() {
  const fromUrl = new URLSearchParams(location.search).get("code");
  try {
    if (fromUrl) localStorage.setItem("saboot-code", fromUrl);
    return fromUrl || localStorage.getItem("saboot-code") || "";
  } catch { return fromUrl || ""; }
}
const setStatus = (t) => ($("status").textContent = t);

$("call").addEventListener("click", () => (ws ? hangUp() : start().catch((e) => { setStatus(`Couldn't start: ${e.message}`); hangUp(); })));

async function start() {
  resetUi();
  setStatus("Connecting…");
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
    setStatus("Live · speak naturally");
    $("call").classList.add("live");
    $("call-label").textContent = "End call";
  };
  ws.onclose = () => hangUp(true);
  ws.onmessage = (m) => (typeof m.data === "string" ? onEvent(JSON.parse(m.data)) : playPcm(m.data));
  node.port.onmessage = ({ data }) => {
    if (data.level > 0.02) lastVoiceAt = performance.now();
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
}

// ---------- agent audio ----------
function playPcm(buf) {
  if (!playCtx) return;
  if (!agentSpeaking) {
    agentSpeaking = true;
    if (lastVoiceAt) $("latency").textContent = `${((performance.now() - lastVoiceAt) / 1000).toFixed(2)} s`;
  }
  const i16 = new Int16Array(buf);
  const f32 = new Float32Array(i16.length);
  for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 0x8000;
  const ab = playCtx.createBuffer(1, f32.length, 24000);
  ab.copyToChannel(f32, 0);
  const s = playCtx.createBufferSource();
  s.buffer = ab;
  s.connect(playCtx.destination);
  playAt = Math.max(playAt, playCtx.currentTime + 0.02);
  s.start(playAt);
  playAt += ab.duration;
  sources.push(s);
  s.onended = () => (sources = sources.filter((x) => x !== s));
}
function flushPlayback() {
  sources.forEach((s) => { try { s.stop(); } catch {} });
  sources = [];
  playAt = 0;
}

// ---------- events ----------
function onEvent(ev) {
  switch (ev.type) {
    case "case": $("case").textContent = ev.case_id; break;
    case "transcript": addText(ev.role, ev.text); break;
    case "turn_complete": agentSpeaking = false; agentLi = callerLi = null; break;
    case "interrupted": flushPlayback(); agentSpeaking = false; agentLi = null; break;
    case "ledger": addLedger(ev.entry); break;
    case "customer": customerId = ev.customer.id; $("customer").textContent = `${ev.customer.name} · ${ev.customer.locality} · ${ev.customer.id}`; break;
    case "photo_request": openCamera(ev.reason); break;
    case "photo_status": showPhotoStatus("Reading the router lights…"); break;
    case "dispatch_requested": setStatus("Waiting for a dispatcher to approve the technician visit…"); break;
    case "handoff": setStatus("Handed to a LineOne specialist with the full case."); break;
    case "language": $("language").textContent = ev.language; break;
    case "stage": $("stage").textContent = ev.stage.replace("_", " "); break;
    case "cost": {
      const el = $("cost");
      el.textContent = `₹${ev.inr.toFixed(2)} · ₹${ev.inr_per_min.toFixed(2)}/min`;
      el.title = `${ev.turns} model turns · ${Object.entries(ev.tokens).map(([k, v]) => `${k} ${v}`).join(" · ")}`;
      break;
    }
    case "notice": setStatus(ev.text); break;
    case "error": setStatus(ev.text); break;
  }
}

function addText(role, text) {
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
  li.scrollIntoView({ block: "end" });
}

function addLedger(e) {
  const li = document.createElement("li");
  if (e.kind === "verdict") li.className = "verdict";
  const kind = document.createElement("span");
  kind.className = `kind k-${e.kind}`;
  kind.textContent = e.kind;
  const body = document.createElement("div");
  const txt = document.createElement("div");
  txt.className = "txt";
  txt.textContent = e.text;
  const src = document.createElement("div");
  src.className = "src";
  src.textContent = `${e.source || ""} · ${new Date(e.t).toLocaleTimeString()}`;
  body.append(txt, src);
  if (e.kind === "policy" && e.data?.passages?.length) {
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
  li.scrollIntoView({ block: "end" });
  if (e.source === "camera") showPhotoStatus(`Router photo: ${e.text.replace("router photo: ", "")}`);
}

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
  $("customer").textContent = "";
  $("latency").textContent = "–";
  $("stage").textContent = $("cost").textContent = "–";
  $("language").textContent = "–";
  $("photo-status").hidden = true;
  agentLi = callerLi = null;
  customerId = null;
}
