import { drawFieldMap } from "./field_map.js";
import { MarionetteClient } from "./generated/marionette.client.js";
import {
  MARIONETTE_CONFIG_SHA256,
  MARIONETTE_PROJECT,
  type Pose2D,
  type SafetyState,
} from "./generated/marionette.types.js";

const OPERATOR_ID = "pwa_operator";
const HEARTBEAT_MS = 100;

let currentBaseUrl = window.location.origin;
let client = new MarionetteClient({
  baseUrl: currentBaseUrl,
  operatorId: OPERATOR_ID,
});

let ws: WebSocket | null = null;
let hbTimer: ReturnType<typeof setInterval> | null = null;
let previewTimer: ReturnType<typeof setInterval> | null = null;
let previewEnabled = false;
let pingSentAt = 0;
const trail: Array<[number, number]> = [];

const endpointSelect = document.getElementById("endpoint-select") as HTMLSelectElement | null;
const previewBtn = document.getElementById("btn-toggle-preview");
const previewImg = document.getElementById("vision-preview") as HTMLImageElement | null;

const preflightEl = document.getElementById("preflight-output");
const hashEl = document.getElementById("hash-status");
const telemetryEl = document.getElementById("telemetry-output");
const statePill = document.getElementById("state-pill");
const rttPill = document.getElementById("rtt-pill");
const canvas = document.getElementById("map-canvas") as HTMLCanvasElement | null;
const ctx = canvas ? canvas.getContext("2d") : null;

interface WsMessage {
  type?: string;
  state?: SafetyState;
  lease?: { state?: SafetyState };
  pose?: Partial<Pose2D>;
}

async function loadPreflight(): Promise<void> {
  const res = await fetch(`${currentBaseUrl}/preflight`);
  const data = (await res.json()) as { config_sha256?: string };
  if (preflightEl) preflightEl.textContent = JSON.stringify(data, null, 2);
  if (hashEl) {
    const match = data.config_sha256 === MARIONETTE_CONFIG_SHA256;
    hashEl.textContent = `${MARIONETTE_PROJECT} SHA-256: ${match ? "MATCH" : "MISMATCH"}`;
  }
}

function refreshVisionPreview(): void {
  if (!previewEnabled || !previewImg || document.hidden) return;
  previewImg.src = `${currentBaseUrl}/vision/preview.svg?t=${Date.now()}`;
}

function switchEndpoint(nextUrl: string): void {
  if (hbTimer !== null) {
    clearInterval(hbTimer);
    hbTimer = null;
  }
  zeroVelocity();
  if (ws) {
    ws.close();
    ws = null;
  }
  trail.length = 0;
  currentBaseUrl = nextUrl === "origin" ? window.location.origin : nextUrl;
  client = new MarionetteClient({
    baseUrl: currentBaseUrl,
    operatorId: OPERATOR_ID,
  });
  if (canvas) drawFieldMap(ctx, canvas.width, canvas.height, null, trail);
  void loadPreflight();
  refreshVisionPreview();
  connectWs();
}

function sendWs(type: string, extra: Record<string, unknown> = {}): void {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  ws.send(client.buildWsMessage(type, extra));
}

function zeroVelocity(): void {
  sendWs("cmd_vel", { vx: 0.0, wz: 0.0 });
}

function connectWs(): void {
  ws = new WebSocket(client.wsUrl());
  ws.onmessage = (ev: MessageEvent<string>) => {
    if (telemetryEl) telemetryEl.textContent = ev.data;
    try {
      const msg = JSON.parse(ev.data) as WsMessage;
      const nextState = msg.lease?.state ?? msg.state;
      if (statePill && nextState) statePill.textContent = nextState;
      if (canvas && msg.pose) drawFieldMap(ctx, canvas.width, canvas.height, msg.pose, trail);
      if (rttPill && msg.type === "pong" && pingSentAt > 0) {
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

document.getElementById("btn-acquire")?.addEventListener("click", () => {
  sendWs("acquire_lease");
  if (hbTimer !== null) clearInterval(hbTimer);
  hbTimer = setInterval(() => sendWs("heartbeat"), HEARTBEAT_MS);
});

document.getElementById("btn-release")?.addEventListener("click", () => {
  if (hbTimer !== null) clearInterval(hbTimer);
  zeroVelocity();
  sendWs("release_lease");
});

const driveBtn = document.getElementById("btn-drive");
driveBtn?.addEventListener("pointerdown", () => sendWs("cmd_vel", { vx: 0.4, wz: 0.0 }));
driveBtn?.addEventListener("pointerup", zeroVelocity);
driveBtn?.addEventListener("pointercancel", zeroVelocity);

document.getElementById("btn-stop")?.addEventListener("click", zeroVelocity);
document.getElementById("btn-arm")?.addEventListener("click", () => sendWs("mission_command", { action: "ARM" }));
document.getElementById("btn-start")?.addEventListener("click", () => sendWs("mission_command", { action: "START" }));
document.getElementById("btn-mark")?.addEventListener("click", () => sendWs("mark_clip", { label: "pwa_mark" }));
document.getElementById("btn-estop")?.addEventListener("click", () => {
  if (hbTimer !== null) clearInterval(hbTimer);
  sendWs("estop");
});
document.getElementById("btn-reset")?.addEventListener("click", () => sendWs("reset_estop"));

window.addEventListener("blur", zeroVelocity);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) zeroVelocity();
});

endpointSelect?.addEventListener("change", () => {
  switchEndpoint(endpointSelect.value);
});

previewBtn?.addEventListener("click", () => {
  previewEnabled = !previewEnabled;
  if (previewBtn) {
    previewBtn.textContent = previewEnabled ? "Disable Vision Preview" : "Enable Vision Preview";
  }
  if (previewImg) previewImg.style.display = previewEnabled ? "block" : "none";
  if (previewTimer !== null) {
    clearInterval(previewTimer);
    previewTimer = null;
  }
  if (previewEnabled) {
    refreshVisionPreview();
    previewTimer = setInterval(refreshVisionPreview, 1000);
  }
});

if (canvas) drawFieldMap(ctx, canvas.width, canvas.height, null, trail);
void loadPreflight();
connectWs();
