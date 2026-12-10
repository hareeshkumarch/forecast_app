"use client";

import { useEffect, useRef } from "react";

type Point = { x: number; y: number };
type Project = (x: number, y: number, z: number) => Point;
type Material = { top: string; front: string; side: string; edge: string };
type Angle = { yaw: number; pitch: number };
type Period = { month: string; value: number; range?: readonly [number, number] };

const PLATFORM = { top: "#19191c", front: "#131315", side: "#171719", edge: "#38373a" };
const ACTUAL = { top: "#a0a7b2", front: "#646d7b", side: "#424955", edge: "#a0a7b2" };
const FORECAST = { top: "#ffd38d", front: "#d59453", side: "#a76035", edge: "#f4b875" };
const RANGE = { top: "#ffca854f", front: "#fbb67332", side: "#e5a36838", edge: "#ffce8f79" };
const PERIODS: readonly Period[] = [
  { month: "Jan", value: 72 },
  { month: "Feb", value: 88 },
  { month: "Mar", value: 81 },
  { month: "Apr", value: 106 },
  { month: "May", value: 116, range: [101, 132] },
  { month: "Jun", value: 128, range: [105, 152] },
  { month: "Jul", value: 136, range: [107, 173] },
];
const UNIT_HEIGHT = 0.0145;
const PERIOD_SPACING = 1.1;
const REST = { yaw: -0.28, pitch: 0.46 };

const periodCenter = (index: number) => (index - (PERIODS.length - 1) / 2) * PERIOD_SPACING;
const FORECAST_BOUNDARY = periodCenter(PERIODS.findIndex((period) => period.range)) - PERIOD_SPACING / 2;
const DESCRIPTION = "Three-dimensional demand forecast in illustrative monthly units. " + PERIODS.map(
  ({ month, value, range }) => range
    ? month + " forecast " + value + ", range " + range.join(" to ")
    : month + " actual " + value,
).join(". ") + ".";

function polygon(
  context: CanvasRenderingContext2D,
  points: Point[],
  fill: string | CanvasGradient,
  edge: string,
) {
  const [first, ...rest] = points;
  if (!first) return;
  context.beginPath();
  context.moveTo(first.x, first.y);
  for (const point of rest) context.lineTo(point.x, point.y);
  context.closePath();
  context.fillStyle = fill;
  context.fill();
  context.strokeStyle = edge;
  context.stroke();
}

function block(
  context: CanvasRenderingContext2D,
  project: Project,
  start: number,
  end: number,
  bottom: number,
  top: number,
  depth: number,
  material: Material,
) {
  const nearLeft = project(start, top, depth);
  const nearRight = project(end, top, depth);
  const farLeft = project(start, top, -depth);
  const bottomLeft = project(start, bottom, depth);

  polygon(context, [farLeft, nearLeft, bottomLeft, project(start, bottom, -depth)], material.side, material.edge);
  polygon(context, [nearLeft, nearRight, project(end, bottom, depth), bottomLeft], material.front, material.edge);
  polygon(context, [farLeft, project(end, top, -depth), nearRight, nearLeft], material.top, material.edge);
}

function line(context: CanvasRenderingContext2D, start: Point, end: Point, color: string) {
  context.beginPath();
  context.strokeStyle = color;
  context.moveTo(start.x, start.y);
  context.lineTo(end.x, end.y);
  context.stroke();
}

function drawAxes(context: CanvasRenderingContext2D, project: Project, width: number) {
  const labelSize = Math.max(10, Math.min(13, width / 47));
  context.font = "500 " + labelSize + "px system-ui";
  context.textBaseline = "middle";
  context.textAlign = "right";
  context.fillStyle = "#afabb2";
  for (const value of [0, 50, 100, 150]) {
    const y = value * UNIT_HEIGHT;
    const start = project(-3.86, y, 0);
    line(context, start, project(3.86, y, 0), "#454148");
    context.fillText(String(value), start.x - 6, start.y);
  }

  context.setLineDash([4, 4]);
  const cutoff = project(FORECAST_BOUNDARY, 0.01, 0);
  line(context, cutoff, project(FORECAST_BOUNDARY, 2.55, 0), "#be956e93");
  line(context, cutoff, project(FORECAST_BOUNDARY, 0.01, 1.42), "#be956e93");
  context.setLineDash([]);

  context.textAlign = "center";
  PERIODS.forEach((period, index) => {
    const point = project(periodCenter(index), 0.03, 1.35);
    context.fillStyle = period.range ? "#ffd194" : "#d1cbd3";
    context.fillText(period.month, point.x, point.y);
  });
}

function drawScene(context: CanvasRenderingContext2D, width: number, height: number, angle: Angle) {
  const scale = Math.min(width / 10.35, height / 5.3);
  const yawCos = Math.cos(angle.yaw);
  const yawSin = Math.sin(angle.yaw);
  const pitchCos = Math.cos(angle.pitch);
  const pitchSin = Math.sin(angle.pitch);
  const project: Project = (x, y, z) => {
    const across = x * yawCos - z * yawSin;
    const forward = x * yawSin + z * yawCos;
    const elevation = y * pitchCos - forward * pitchSin;
    const depth = y * pitchSin + forward * pitchCos;
    const perspective = scale * 19 / (19 - depth);
    return { x: width / 2 + across * perspective, y: height * 0.62 - elevation * perspective };
  };

  context.clearRect(0, 0, width, height);
  context.lineWidth = 1;
  context.lineJoin = "round";

  const ground = project(0, -0.27, 0.3);
  context.save();
  context.fillStyle = "#0c0b0a";
  context.shadowColor = "#000";
  context.shadowBlur = 24;
  context.beginPath();
  context.ellipse(ground.x, ground.y, scale * 3.9, scale * 0.82, -0.12, 0, Math.PI * 2);
  context.fill();
  context.restore();

  block(context, project, -4.25, 4.27, -0.2, 0, 1.8, PLATFORM);
  const landing = project(2.05, 0.02, 0.4);
  const radius = scale * 2.15;
  const glow = context.createRadialGradient(landing.x, landing.y, 0, landing.x, landing.y, radius);
  glow.addColorStop(0, "#ee8e4334");
  glow.addColorStop(1, "#ee8e4300");
  context.fillStyle = glow;
  context.fillRect(landing.x - radius, landing.y - radius, radius * 2, radius * 2);

  drawAxes(context, project, width);
  for (let index = PERIODS.length - 1; index >= 0; index--) {
    const period = PERIODS[index]!;
    const center = periodCenter(index);
    block(context, project, center - 0.29, center + 0.29, 0.015, period.value * UNIT_HEIGHT, 0.36, period.range ? FORECAST : ACTUAL);
    if (period.range) {
      const [low, high] = period.range;
      block(context, project, center - 0.43, center + 0.43, low * UNIT_HEIGHT, high * UNIT_HEIGHT, 0.49, RANGE);
    }
  }
}

export function ForecastArtwork() {
  const illustration = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = illustration.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let current = REST;
    let target = REST;
    let width = 0;
    let height = 0;
    let frame = 0;

    const paint = () => {
      if (width && height) drawScene(context, width, height, current);
    };

    const resize = () => {
      const bounds = canvas.getBoundingClientRect();
      width = bounds.width;
      height = bounds.height;
      const density = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * density);
      canvas.height = Math.round(height * density);
      context.setTransform(density, 0, 0, density, 0, 0);
      paint();
    };

    function animate() {
      const yaw = target.yaw - current.yaw;
      const pitch = target.pitch - current.pitch;
      const moving = Math.abs(yaw) > 0.001 || Math.abs(pitch) > 0.001;
      current = moving ? { yaw: current.yaw + yaw * 0.18, pitch: current.pitch + pitch * 0.18 } : target;
      paint();
      frame = moving ? window.requestAnimationFrame(animate) : 0;
    }

    const aim = (event: PointerEvent) => {
      if (reducedMotion.matches || event.pointerType === "touch" || !width || !height) return;
      const bounds = canvas.getBoundingClientRect();
      target = {
        yaw: REST.yaw + ((event.clientX - bounds.left) / width - 0.5) * 0.36,
        pitch: REST.pitch - ((event.clientY - bounds.top) / height - 0.5) * 0.2,
      };
      if (!frame) frame = window.requestAnimationFrame(animate);
    };

    const reset = () => {
      target = REST;
      if (reducedMotion.matches) {
        window.cancelAnimationFrame(frame);
        frame = 0;
        current = REST;
        paint();
      } else if (!frame) {
        frame = window.requestAnimationFrame(animate);
      }
    };

    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    canvas.addEventListener("pointermove", aim);
    canvas.addEventListener("pointerleave", reset);
    reducedMotion.addEventListener("change", reset);
    return () => {
      observer.disconnect();
      window.cancelAnimationFrame(frame);
      canvas.removeEventListener("pointermove", aim);
      canvas.removeEventListener("pointerleave", reset);
      reducedMotion.removeEventListener("change", reset);
    };
  }, []);

  return (
    <figure className="min-w-0 border border-border-strong bg-surface">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 border-b border-border px-3 py-2.5 sm:px-4">
        <span className="text-meta font-semibold text-text-primary">Demand forecast</span>
        <span className="text-caption text-text-secondary">Illustrative monthly units</span>
      </figcaption>
      <div className="relative aspect-[8/5] overflow-hidden bg-[radial-gradient(ellipse_at_75%_64%,#30231c_0%,#1c191c_46%,#131316_88%)]">
        <canvas
          ref={illustration}
          role="img"
          aria-label={DESCRIPTION}
          className="absolute inset-0 size-full"
        />
      </div>
      <ul className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-border px-3 py-2.5 text-caption font-medium text-text-secondary sm:gap-x-5 sm:px-4">
        <li className="inline-flex items-center gap-1.5">
          <span className="size-2 bg-[#818996]" aria-hidden />
          Actuals
        </li>
        <li className="inline-flex items-center gap-1.5">
          <span className="size-2 bg-[#d59453]" aria-hidden />
          Forecast
        </li>
        <li className="inline-flex items-center gap-1.5">
          <span className="size-2 border border-[#bd8e53] bg-[#d59453]/30" aria-hidden />
          Forecast range
        </li>
      </ul>
    </figure>
  );
}
