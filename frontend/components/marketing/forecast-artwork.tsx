"use client";

import { useEffect, useRef } from "react";

type Point = { x: number; y: number };
type Project = (x: number, y: number, z: number) => Point;
type Material = { top: string; front: string; side: string; edge: string };
type Angle = { yaw: number; pitch: number };

const PLATFORM = { top: "#19191c", front: "#131315", side: "#171719", edge: "#38373a" };
const GRAPHITE = { top: "#454449", front: "#26262a", side: "#313035", edge: "#68676c" };
const HISTORY = [
  { start: -3.76, end: -3.04, height: 0.25 },
  { start: -2.92, end: -2.18, height: 0.41 },
  { start: -2.06, end: -1.29, height: 0.53 },
  { start: -1.17, end: -0.45, height: 0.63 },
  { start: -0.33, end: 0.18, height: 0.74 },
];
const SCENARIOS = [
  { height: 1.7, depth: -1.22, length: 3.55, edge: "#ffd597", light: "#ffbd66", shade: "#9d4c1e" },
  { height: 1.08, depth: 0.05, length: 3.91, edge: "#ffc483", light: "#ed9749", shade: "#8b421e" },
  { height: 0.42, depth: 1.25, length: 3.51, edge: "#ffb36c", light: "#d47838", shade: "#74371d" },
];
const REST = { yaw: -0.38, pitch: 0.51 };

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

function ribbonEdge(project: Project, scenario: (typeof SCENARIOS)[number], side: number, inset: number) {
  return Array.from({ length: 25 }, (_, index) => {
    const progress = index / 24;
    const curve = progress * progress * (3 - 2 * progress);
    const height = 0.73 + (scenario.height - 0.73) * curve + 0.17 * Math.sin(progress * Math.PI);
    const spread = scenario.depth * (0.05 + 0.95 * curve);
    return project(0.12 + scenario.length * progress, height + inset, spread + side * (0.175 - 0.04 * progress));
  });
}

function ribbon(context: CanvasRenderingContext2D, project: Project, scenario: (typeof SCENARIOS)[number]) {
  const near = ribbonEdge(project, scenario, 1, 0);
  const far = ribbonEdge(project, scenario, -1, 0);
  const lowerNear = ribbonEdge(project, scenario, 1, -0.085);
  const lowerFar = ribbonEdge(project, scenario, -1, -0.085);
  const first = near[0]!;
  const tip = near.at(-1)!;
  const finish = context.createLinearGradient(first.x, first.y, tip.x, tip.y);
  finish.addColorStop(0, "#a95e316e");
  finish.addColorStop(0.48, scenario.shade);
  finish.addColorStop(1, scenario.light);

  polygon(context, [...near, ...lowerNear.slice().reverse()], scenario.shade, "#bb764e");
  polygon(context, [...far, ...near.slice().reverse()], finish, scenario.edge);
  polygon(context, [tip, far.at(-1)!, lowerFar.at(-1)!, lowerNear.at(-1)!], scenario.light, scenario.edge);
}

function drawScene(context: CanvasRenderingContext2D, width: number, height: number, angle: Angle) {
  const scale = Math.min(width / 10.25, height / 5.45);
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
    return { x: width / 2 + across * perspective, y: height * 0.56 - elevation * perspective };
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

  const seams: [Point, Point][] = [
    [project(-4, 0.01, 0), project(4.03, 0.01, 0)],
    [project(0.15, 0.01, -1.63), project(0.15, 0.01, 1.63)],
  ];
  context.beginPath();
  context.strokeStyle = "#474145";
  for (const [start, end] of seams) {
    context.moveTo(start.x, start.y);
    context.lineTo(end.x, end.y);
  }
  context.stroke();

  for (const piece of HISTORY) {
    block(context, project, piece.start, piece.end, 0.015, piece.height, 0.39, GRAPHITE);
  }

  for (const scenario of SCENARIOS) ribbon(context, project, scenario);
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
      <div className="relative aspect-[8/5] overflow-hidden bg-[radial-gradient(ellipse_at_72%_52%,#2b211d_0%,#191719_48%,#111113_88%)]">
        <canvas
          ref={illustration}
          role="img"
          aria-label="A three-dimensional sculpture of graphite blocks opening into three amber paths."
          className="absolute inset-0 size-full"
        />
      </div>
      <figcaption className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-border px-3 py-2.5 text-caption font-medium text-text-secondary sm:px-4">
        <span className="inline-flex items-center gap-2">
          <span className="size-2 bg-[#7b7b80]" aria-hidden />
          Historical demand
        </span>
        <span className="inline-flex items-center gap-2">
          <span className="size-2 bg-[#c57826]" aria-hidden />
          Forecast scenarios
        </span>
      </figcaption>
    </figure>
  );
}
