(() => {
  const OPERATOR_ID = "pwa_operator";
  const HEARTBEAT_MS = 100;
  let ws = null;
  let hbTimer = null;
  let pingSentAt = 0;
  const trail = [];

  const preflightEl = document.getElementById("preflight-output");
  const hashEl = document.getElementById("hash-status");
  const telemetryEl = document.getElementById("telemetry-output");
  const statePill = document.getElementById("state-pill");
  const rttPill = document.getElementById("rtt-pill");
  const canvas = document.getElementById("map-canvas");
  const ctx = canvas ? canvas.getContext("2d") : null;

  async function loadPreflight() {
    const res = await fetch("/preflight");
    const data = await res.json();
    preflightEl.textContent = JSON.stringify(data, null, 2);
    hashEl.textContent = data.config_sha256 ? `Config SHA-256: ${data.config_sha256.slice(0, 12)}...` : "No config SHA-256";
  }

  function drawMap(pose) {
    if (!ctx) return;
    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    const toX = (x) => 80 + x * 180;
    const toY = (y) => 110 - y * 80;
    ctx.strokeStyle = "#38bdf8";
    ctx.beginPath();
    ctx.arc(toX(1.0), toY(0.0), 10, 0, Math.PI * 2);
    ctx.stroke();
    if (pose && typeof pose.x === "number" && typeof pose.y === "number") {
      trail.push([pose.x, pose.y]);
      if (trail.length > 60) trail.shift();
      ctx.strokeStyle = "#a78bfa";
      ctx.beginPath();
      trail.forEach(([tx, ty], i) => (i === 0 ? ctx.moveTo(toX(tx), toY(ty)) : ctx.lineTo(toX(tx), toY(ty))));
      ctx.stroke();
      ctx.fillStyle = "#38bdf8";
      ctx.beginPath();
      ctx.arc(toX(pose.x), toY(pose.y), 6, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function sendWs(type, extra = {}) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type, operator_id: OPERATOR_ID, ...extra }));
  }

  function zeroVelocity() {
    sendWs("cmd_vel", { vx: 0.0, wz: 0.0 });
  }

  function connectWs() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws`);
    ws.onmessage = (ev) => {
      telemetryEl.textContent = ev.data;
      try {
        const msg = JSON.parse(ev.data);
        if (msg.lease && msg.lease.state) statePill.textContent = msg.lease.state;
        if (msg.state) statePill.textContent = msg.state;
        if (msg.pose) drawMap(msg.pose);
        if (msg.type === "pong" && pingSentAt > 0) {
          rttPill.textContent = `RTT ${Math.round(performance.now() - pingSentAt)} ms`;
        }
      } catch {
        // ignore non-JSON frames
      }
    };
    ws.onopen = () => {
      sendWs("subscribe_telemetry", { hz: 10 });
      pingSentAt = performance.now();
      sendWs("ping");
    };
  }

  document.getElementById("btn-acquire").onclick = () => {
    sendWs("acquire_lease");
    clearInterval(hbTimer);
    hbTimer = setInterval(() => sendWs("heartbeat"), HEARTBEAT_MS);
  };
  document.getElementById("btn-release").onclick = () => {
    clearInterval(hbTimer);
    zeroVelocity();
    sendWs("release_lease");
  };
  const driveBtn = document.getElementById("btn-drive");
  driveBtn.addEventListener("pointerdown", () => sendWs("cmd_vel", { vx: 0.4, wz: 0.0 }));
  driveBtn.addEventListener("pointerup", zeroVelocity);
  driveBtn.addEventListener("pointercancel", zeroVelocity);
  document.getElementById("btn-stop").onclick = zeroVelocity;
  document.getElementById("btn-arm").onclick = () => sendWs("mission_command", { action: "ARM" });
  document.getElementById("btn-start").onclick = () => sendWs("mission_command", { action: "START" });
  document.getElementById("btn-mark").onclick = () => sendWs("mark_clip", { label: "pwa_mark" });
  document.getElementById("btn-estop").onclick = () => {
    clearInterval(hbTimer);
    sendWs("estop");
  };
  document.getElementById("btn-reset").onclick = () => sendWs("reset_estop");

  window.addEventListener("blur", zeroVelocity);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) zeroVelocity();
  });

  drawMap(null);
  void loadPreflight();
  connectWs();
})();
