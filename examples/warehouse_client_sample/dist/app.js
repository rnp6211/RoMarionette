(() => {
  const OPERATOR_ID = "pwa_operator";
  const HEARTBEAT_MS = 100;
  let ws = null;
  let hbTimer = null;

  const preflightEl = document.getElementById("preflight-output");
  const telemetryEl = document.getElementById("telemetry-output");

  async function loadPreflight() {
    const res = await fetch("/preflight");
    const data = await res.json();
    preflightEl.textContent = JSON.stringify(data, null, 2);
  }

  function sendWs(type, extra = {}) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type, operator_id: OPERATOR_ID, ...extra }));
  }

  function connectWs() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws`);
    ws.onmessage = (ev) => {
      telemetryEl.textContent = ev.data;
    };
    ws.onopen = () => sendWs("subscribe_telemetry", { hz: 10 });
  }

  document.getElementById("btn-acquire").onclick = () => {
    sendWs("acquire_lease");
    clearInterval(hbTimer);
    hbTimer = setInterval(() => sendWs("heartbeat"), HEARTBEAT_MS);
  };
  document.getElementById("btn-release").onclick = () => {
    clearInterval(hbTimer);
    sendWs("release_lease");
  };
  document.getElementById("btn-drive").onclick = () =>
    sendWs("cmd_vel", { vx: 0.4, wz: 0.0 });
  document.getElementById("btn-stop").onclick = () =>
    sendWs("cmd_vel", { vx: 0.0, wz: 0.0 });
  document.getElementById("btn-mark").onclick = () =>
    sendWs("mark_clip", { label: "pwa_mark" });
  document.getElementById("btn-estop").onclick = () => {
    clearInterval(hbTimer);
    sendWs("estop");
  };
  document.getElementById("btn-reset").onclick = () => sendWs("reset_estop");

  void loadPreflight();
  connectWs();
})();
