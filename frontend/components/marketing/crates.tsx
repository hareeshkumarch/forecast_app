type Point = [number, number];
type Segment = [Point, Point];

const WIDTH: Point = [188.5, -69];
const DEPTH: Point = [111, 70];
const HEIGHT: Point = [13.5, 97.5];
const STACK: Point = [33, 115];
const DELAYS = [0, -3, -6];
const GRAIN = 24;
const BANDS = 16;

const add = (...points: Point[]): Point =>
  points.reduce<Point>(([x, y], [px, py]) => [x + px, y + py], [0, 0]);
const scale = ([x, y]: Point, by: number): Point => [x * by, y * by];
const fractions = (count: number) => Array.from({ length: count - 1 }, (_, k) => (k + 1) / count);
const outline = (points: Point[]) =>
  points.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");

function crate(index: number) {
  const origin = scale(STACK, index);
  const top = add(origin, WIDTH);
  return {
    faces: [
      [origin, top, add(top, HEIGHT), add(origin, HEIGHT)],
      [top, add(top, DEPTH), add(top, DEPTH, HEIGHT), add(top, HEIGHT)],
      [add(origin, HEIGHT), add(top, HEIGHT), add(top, DEPTH, HEIGHT), add(origin, DEPTH, HEIGHT)],
    ],
    grain: fractions(GRAIN).flatMap((t): Segment[] => {
      const drop = scale(HEIGHT, t);
      return [
        [add(origin, drop), add(top, drop)],
        [add(top, drop), add(top, DEPTH, drop)],
      ];
    }),
    bands: fractions(BANDS).map((t): Segment => {
      const start = add(origin, HEIGHT, scale(WIDTH, t));
      return [start, add(start, DEPTH)];
    }),
  };
}

const CRATES = DELAYS.map((delay, index) => ({ delay, ...crate(index) }));
const CORNERS = CRATES.flatMap(({ faces }) => faces.flat());
const PAD = 2;
const MIN_X = Math.min(...CORNERS.map(([x]) => x)) - PAD;
const MIN_Y = Math.min(...CORNERS.map(([, y]) => y)) - PAD;
const VIEW_WIDTH = Math.max(...CORNERS.map(([x]) => x)) - MIN_X + PAD;
const VIEW_HEIGHT = Math.max(...CORNERS.map(([, y]) => y)) - MIN_Y + PAD;

function Lines({ segments, width }: { segments: Segment[]; width: number }) {
  return (
    <path
      d={segments
        .map(([[x1, y1], [x2, y2]]) => `M${x1.toFixed(1)} ${y1.toFixed(1)}L${x2.toFixed(1)} ${y2.toFixed(1)}`)
        .join("")}
      stroke="var(--border-strong)"
      strokeOpacity={0.6}
      strokeWidth={width}
    />
  );
}

export function Crates({ className }: { className?: string }) {
  return (
    <svg
      viewBox={`${MIN_X.toFixed(1)} ${MIN_Y.toFixed(1)} ${VIEW_WIDTH.toFixed(1)} ${VIEW_HEIGHT.toFixed(1)}`}
      className={className}
      fill="none"
      aria-hidden
    >
      {CRATES.map(({ delay, faces, grain, bands }) => (
        <g key={delay} className="crate" style={{ ["--drift-delay" as string]: `${delay}s` }}>
          {faces.map((face) => (
            <polygon key={outline(face)} points={outline(face)} fill="var(--canvas)" />
          ))}
          <Lines segments={grain} width={1} />
          <Lines segments={bands} width={1.6} />
          {faces.map((face) => (
            <polygon
              key={`edge-${outline(face)}`}
              points={outline(face)}
              stroke="var(--text-muted)"
              strokeOpacity="0.75"
              strokeWidth="0.9"
              strokeLinejoin="round"
            />
          ))}
        </g>
      ))}
    </svg>
  );
}
