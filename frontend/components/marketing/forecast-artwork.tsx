"use client";

import { useEffect, useRef } from "react";

type Point = { x: number; y: number };
type Project = (x: number, y: number, z: number) => Point;
type Material = { top: string; front: string; side: string; edge: string };
type Angle = { yaw: number; pitch: number };
type Period = { month: string; value: number; range?: readonly [number, number] };
type Palette = { platform: Material; ground: string; glow: string; grid: string; label: string; forecastLabel: string; cutoff: string };
type Pose = Angle & { time: number; grow: number };
type Layer = { image: HTMLCanvasElement; width: number; height: number };
type Layers = { key: string; ground: Layer | null; glow: Layer | null };

const PALETTES: Record<"dark" | "light", Palette> = {
  dark: {
    platform: { top: "#19191c", front: "#131315", side: "#171719", edge: "#38373a" },
    ground: "#0c0b0a",
    glow: "#ee8e43",
    grid: "#454148",
    label: "#d1cbd3",
    forecastLabel: "#ffd194",
    cutoff: "#be956e93",
  },
  light: {
    platform: { top: "#ececef", front: "#d9d9de", side: "#e2e2e6", edge: "#c3c3ca" },
    ground: "#d4d4d9",
    glow: "#e9893a",
    grid: "#d0d0d6",
    label: "#52525b",
    forecastLabel: "#a55f26",
    cutoff: "#b98655",
  },
};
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
const GROW_MS = 1500;
const BAR_STAGGER = 0.085;
const BAR_SPAN = 0.46;
const RANGE_LAG = 2.2;
const INTRO_MS = GROW_MS * ((PERIODS.length - 1 + RANGE_LAG) * BAR_STAGGER + BAR_SPAN);
const SETTLED = 0.001;
// Once the bars have grown the scene only sways, a few pixels a second. About twelve frames a
// second carries that, and halves what an open tab asks of a phone. Following the pointer and
// the opening animation still run at the display's full rate.
const AMBIENT_FRAME_DELAY_MS = 66;

const periodCenter = (index: number) => (index - (PERIODS.length - 1) / 2) * PERIOD_SPACING;
const FIRST_FORECAST = PERIODS.findIndex((period) => period.range);
const FORECAST_BOUNDARY = periodCenter(FIRST_FORECAST) - PERIOD_SPACING / 2;
const ACTUAL_MONTHS = `${PERIODS[0]!.month}–${PERIODS[FIRST_FORECAST - 1]!.month}`;
const FORECAST_MONTHS = `${PERIODS[FIRST_FORECAST]!.month}–${PERIODS.at(-1)!.month}`;
const DESCRIPTION = "Three-dimensional demand forecast in illustrative monthly units. " + PERIODS.map(
  ({ month, value, range }) => range
    ? month + " forecast " + value + ", range " + range.join(" to ")
    : month + " actual " + value,
).join(". ") + ".";

const clamp = (value: number) => Math.min(1, Math.max(0, value));
const easeOut = (value: number) => 1 - Math.pow(1 - clamp(value), 3);
const growth = (progress: number, index: number) =>
  easeOut((progress - index * BAR_STAGGER) / BAR_SPAN);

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

function drawAxes(
  context: CanvasRenderingContext2D,
  project: Project,
  width: number,
  palette: Palette,
  reveal: number,
) {
  const labelSize = Math.max(10, Math.min(13, width / 47));
  context.font = "500 " + labelSize + "px system-ui";
  context.textBaseline = "middle";
  context.textAlign = "right";
  context.globalAlpha = reveal;
  for (const value of [0, 50, 100, 150]) {
    const y = value * UNIT_HEIGHT;
    const start = project(-3.86, y, 0);
    line(context, start, project(3.86, y, 0), palette.grid);
    context.fillStyle = palette.label;
    context.fillText(String(value), start.x - 6, start.y);
  }

  context.setLineDash([4, 4]);
  const cutoff = project(FORECAST_BOUNDARY, 0.01, 0);
  line(context, cutoff, project(FORECAST_BOUNDARY, 2.55, 0), palette.cutoff);
  line(context, cutoff, project(FORECAST_BOUNDARY, 0.01, 1.42), palette.cutoff);
  context.setLineDash([]);

  context.textAlign = "center";
  PERIODS.forEach((period, index) => {
    const point = project(periodCenter(index), 0.03, 1.35);
    context.fillStyle = period.range ? palette.forecastLabel : palette.label;
    context.fillText(period.month, point.x, point.y);
  });
  context.globalAlpha = 1;
}

const GROUND_BLUR = 24;
const GROUND_TILT = -0.12;
const GROUND_REACH = { x: 3.9, y: 0.82 };
const GLOW_REACH = 2.15;

const sceneScale = (width: number, height: number) => Math.min(width / 10.35, height / 5.3);

function groundShadow(context: CanvasRenderingContext2D, at: Point, scale: number, palette: Palette) {
  context.save();
  context.fillStyle = palette.ground;
  context.shadowColor = palette.ground;
  context.shadowBlur = GROUND_BLUR;
  context.beginPath();
  context.ellipse(at.x, at.y, scale * GROUND_REACH.x, scale * GROUND_REACH.y, GROUND_TILT, 0, Math.PI * 2);
  context.fill();
  context.restore();
}

function glowDisc(context: CanvasRenderingContext2D, at: Point, radius: number, palette: Palette) {
  const glow = context.createRadialGradient(at.x, at.y, 0, at.x, at.y, radius);
  glow.addColorStop(0, palette.glow + "40");
  glow.addColorStop(1, palette.glow + "00");
  context.fillStyle = glow;
  context.fillRect(at.x - radius, at.y - radius, radius * 2, radius * 2);
}

function prerender(
  width: number,
  height: number,
  density: number,
  draw: (context: CanvasRenderingContext2D, centre: Point) => void,
): Layer | null {
  const image = document.createElement("canvas");
  image.width = Math.max(1, Math.ceil(width * density));
  image.height = Math.max(1, Math.ceil(height * density));
  const context = image.getContext("2d");
  if (!context) return null;
  context.scale(density, density);
  draw(context, { x: width / 2, y: height / 2 });
  return { image, width, height };
}

// The blurred ground shadow and the glow are the two costly fills in a frame, and the sway
// never changes their shape, only where they sit. They are drawn once for a given size and
// theme and stamped into each frame after that, which is what the scene repaints forever.
function layersFor(scale: number, density: number, palette: Palette, held: Layers | null): Layers {
  const key = [scale, density, palette.ground, palette.glow].join(":");
  if (held?.key === key) return held;

  const cos = Math.cos(GROUND_TILT);
  const sin = Math.sin(GROUND_TILT);
  const reachX = scale * GROUND_REACH.x;
  const reachY = scale * GROUND_REACH.y;
  const margin = GROUND_BLUR * 2;
  const radius = scale * GLOW_REACH;

  return {
    key,
    ground: prerender(
      2 * (Math.hypot(reachX * cos, reachY * sin) + margin),
      2 * (Math.hypot(reachX * sin, reachY * cos) + margin),
      density,
      (context, centre) => groundShadow(context, centre, scale, palette),
    ),
    glow: prerender(radius * 2, radius * 2, density, (context, centre) =>
      glowDisc(context, centre, radius, palette),
    ),
  };
}

function stamp(context: CanvasRenderingContext2D, layer: Layer, at: Point) {
  context.drawImage(layer.image, at.x - layer.width / 2, at.y - layer.height / 2, layer.width, layer.height);
}

function drawScene(
  context: CanvasRenderingContext2D,
  width: number,
  height: number,
  pose: Pose,
  palette: Palette,
  layers: Layers,
) {
  const { time, grow } = pose;
  const yaw = pose.yaw + Math.sin(time * 0.55) * 0.07;
  const pitch = pose.pitch + Math.sin(time * 0.4) * 0.022;
  const scale = sceneScale(width, height);
  const yawCos = Math.cos(yaw);
  const yawSin = Math.sin(yaw);
  const pitchCos = Math.cos(pitch);
  const pitchSin = Math.sin(pitch);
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
  if (layers.ground) stamp(context, layers.ground, ground);
  else groundShadow(context, ground, scale, palette);

  block(context, project, -4.25, 4.27, -0.2, 0, 1.8, palette.platform);
  const landing = project(2.05, 0.02, 0.4);
  context.save();
  context.globalAlpha = 0.7 + 0.3 * Math.sin(time * 1.3);
  if (layers.glow) stamp(context, layers.glow, landing);
  else glowDisc(context, landing, scale * GLOW_REACH, palette);
  context.restore();

  context.save();
  context.lineDashOffset = -time * 9;
  drawAxes(context, project, width, palette, easeOut(grow * 3));
  context.restore();

  for (let index = PERIODS.length - 1; index >= 0; index--) {
    const period = PERIODS[index]!;
    const center = periodCenter(index);
    const rise = growth(grow, index);
    if (rise <= 0) continue;
    const breath = period.range ? 1 + 0.03 * Math.sin(time * 1.7 + index * 0.9) : 1;
    block(
      context,
      project,
      center - 0.29,
      center + 0.29,
      0.015,
      Math.max(0.02, period.value * UNIT_HEIGHT * rise * breath),
      0.36,
      period.range ? FORECAST : ACTUAL,
    );
    if (!period.range) continue;
    const reveal = growth(grow, index + RANGE_LAG);
    if (reveal <= 0) continue;
    const [low, high] = period.range;
    const spread = 1 + 0.045 * Math.sin(time * 1.7 + index * 0.9 + 1.2);
    context.save();
    context.globalAlpha = 0.8 + 0.2 * Math.sin(time * 1.7 + index * 0.9);
    block(
      context,
      project,
      center - 0.43,
      center + 0.43,
      (period.value - (period.value - low) * reveal * spread) * UNIT_HEIGHT,
      (period.value + (high - period.value) * reveal * spread) * UNIT_HEIGHT,
      0.49,
      RANGE,
    );
    context.restore();
  }
}

export function ForecastArtwork() {
  const illustration = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = illustration.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;

    const root = document.documentElement;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const began = performance.now();
    let current: Angle = REST;
    let target: Angle = REST;
    let visible = true;
    let width = 0;
    let height = 0;
    let frame = 0;
    let pause = 0;
    let density = 1;
    let layers: Layers | null = null;

    const paint = (now = began) => {
      if (!width || !height) return;
      const still = reducedMotion.matches;
      const pose: Pose = {
        ...current,
        time: still ? 0 : (now - began) / 1000,
        grow: still ? 1 : (now - began) / GROW_MS,
      };
      const palette = PALETTES[root.dataset.theme === "light" ? "light" : "dark"];
      layers = layersFor(sceneScale(width, height), density, palette, layers);
      drawScene(context, width, height, pose, palette, layers);
    };

    const resize = () => {
      const bounds = canvas.getBoundingClientRect();
      width = bounds.width;
      height = bounds.height;
      density = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * density);
      canvas.height = Math.round(height * density);
      context.setTransform(density, 0, 0, density, 0, 0);
      paint(performance.now());
    };

    const halt = () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(pause);
      frame = 0;
      pause = 0;
    };

    const tick = (now: number) => {
      const yaw = target.yaw - current.yaw;
      const pitch = target.pitch - current.pitch;
      current = { yaw: current.yaw + yaw * 0.08, pitch: current.pitch + pitch * 0.08 };
      paint(now);
      if (now - began > INTRO_MS && Math.abs(yaw) + Math.abs(pitch) < SETTLED) {
        pause = window.setTimeout(() => {
          frame = window.requestAnimationFrame(tick);
        }, AMBIENT_FRAME_DELAY_MS);
      } else {
        frame = window.requestAnimationFrame(tick);
      }
    };

    const sync = () => {
      halt();
      if (reducedMotion.matches) {
        current = REST;
        target = REST;
        paint();
      } else if (visible) {
        frame = window.requestAnimationFrame(tick);
      }
    };

    const aim = (event: PointerEvent) => {
      if (reducedMotion.matches || event.pointerType === "touch" || !width || !height) return;
      const bounds = canvas.getBoundingClientRect();
      target = {
        yaw: REST.yaw + ((event.clientX - bounds.left) / width - 0.5) * 0.5,
        pitch: REST.pitch - ((event.clientY - bounds.top) / height - 0.5) * 0.26,
      };
    };

    const release = () => {
      target = REST;
    };

    const resizeObserver = new ResizeObserver(resize);
    const visibility = new IntersectionObserver(([entry]) => {
      visible = entry?.isIntersecting ?? true;
      sync();
    });
    const theme = new MutationObserver(() => paint(performance.now()));

    resize();
    sync();
    resizeObserver.observe(canvas);
    visibility.observe(canvas);
    theme.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
    canvas.addEventListener("pointermove", aim);
    canvas.addEventListener("pointerleave", release);
    reducedMotion.addEventListener("change", sync);
    return () => {
      resizeObserver.disconnect();
      visibility.disconnect();
      theme.disconnect();
      halt();
      canvas.removeEventListener("pointermove", aim);
      canvas.removeEventListener("pointerleave", release);
      reducedMotion.removeEventListener("change", sync);
    };
  }, []);

  return (
    <figure className="min-w-0">
      <canvas
        ref={illustration}
        role="img"
        aria-label={DESCRIPTION}
        className="block aspect-[8/5] w-full"
      />
      <figcaption className="text-center text-meta text-text-secondary">
        Sample sales in units
        <span className="max-[365px]:hidden"> · </span>
        <span className="inline-block max-[365px]:block">
          {ACTUAL_MONTHS} actuals · {FORECAST_MONTHS} forecast
        </span>
      </figcaption>
    </figure>
  );
}
