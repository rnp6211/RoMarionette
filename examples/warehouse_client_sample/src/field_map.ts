import type { Pose2D } from "./generated/marionette.types";

export function drawFieldMap(
  ctx: CanvasRenderingContext2D | null,
  width: number,
  height: number,
  pose: Partial<Pose2D> | null,
  trail: Array<[number, number]>,
): void {
  if (!ctx) return;
  ctx.fillStyle = "#0f172a";
  ctx.fillRect(0, 0, width, height);

  const toX = (x: number): number => 80 + x * 180;
  const toY = (y: number): number => height / 2 - y * 80;

  // Dock target at (1.0, 0.0)
  ctx.strokeStyle = "#38bdf8";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(toX(1.0), toY(0.0), 10, 0, Math.PI * 2);
  ctx.stroke();

  if (pose && typeof pose.x === "number" && typeof pose.y === "number") {
    trail.push([pose.x, pose.y]);
    if (trail.length > 60) trail.shift();

    ctx.strokeStyle = "#a78bfa";
    ctx.beginPath();
    trail.forEach(([tx, ty], i) => {
      if (i === 0) ctx.moveTo(toX(tx), toY(ty));
      else ctx.lineTo(toX(tx), toY(ty));
    });
    ctx.stroke();

    ctx.fillStyle = "#38bdf8";
    ctx.beginPath();
    ctx.arc(toX(pose.x), toY(pose.y), 6, 0, Math.PI * 2);
    ctx.fill();
  }
}
