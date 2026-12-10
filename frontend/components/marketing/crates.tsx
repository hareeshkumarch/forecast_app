type Crate = { x: number; y: number; z: number; w: number; d: number; h: number; delay: number };

const CRATES: Crate[] = [
  { x: 0, y: 0, z: 190, w: 250, d: 96, h: 64, delay: 0 },
  { x: 24, y: 30, z: 92, w: 250, d: 96, h: 64, delay: -3 },
  { x: 48, y: 60, z: -6, w: 250, d: 96, h: 64, delay: -6 },
];

const COS = Math.cos(Math.PI / 6);
const SIN = 0.5;

function project(x: number, y: number, z: number): [number, number] {
  return [(x - y) * COS, (x + y) * SIN - z];
}

function polygon(points: [number, number, number][]): string {
  return points
    .map(([x, y, z]) => project(x, y, z).map((value) => value.toFixed(1)).join(","))
    .join(" ");
}

function faces({ x, y, z, w, d, h }: Crate) {
  return {
    top: polygon([
      [x, y, z + h],
      [x + w, y, z + h],
      [x + w, y + d, z + h],
      [x, y + d, z + h],
    ]),
    right: polygon([
      [x + w, y, z],
      [x + w, y + d, z],
      [x + w, y + d, z + h],
      [x + w, y, z + h],
    ]),
    front: polygon([
      [x, y + d, z],
      [x + w, y + d, z],
      [x + w, y + d, z + h],
      [x, y + d, z + h],
    ]),
  };
}

const CORNERS = CRATES.flatMap(({ x, y, z, w, d, h }) =>
  [x, x + w].flatMap((px) =>
    [y, y + d].flatMap((py) => [z, z + h].map((pz) => project(px, py, pz))),
  ),
);
const PAD = 4;
const MIN_X = Math.min(...CORNERS.map(([px]) => px)) - PAD;
const MIN_Y = Math.min(...CORNERS.map(([, py]) => py)) - PAD;
const WIDTH = Math.max(...CORNERS.map(([px]) => px)) - MIN_X + PAD;
const HEIGHT = Math.max(...CORNERS.map(([, py]) => py)) - MIN_Y + PAD;

const HATCHES = [
  { id: "crate-top", angle: 30, gap: 7 },
  { id: "crate-right", angle: 150, gap: 5 },
  { id: "crate-front", angle: 30, gap: 4 },
] as const;

export function Crates({ className }: { className?: string }) {
  return (
    <svg
      viewBox={`${MIN_X.toFixed(1)} ${MIN_Y.toFixed(1)} ${WIDTH.toFixed(1)} ${HEIGHT.toFixed(1)}`}
      className={className}
      fill="none"
      aria-hidden
    >
      <defs>
        {HATCHES.map(({ id, angle, gap }) => (
          <pattern
            key={id}
            id={id}
            width={gap}
            height={gap}
            patternUnits="userSpaceOnUse"
            patternTransform={`rotate(${angle})`}
          >
            <line x1="0" y1="0" x2={gap} y2="0" stroke="var(--border-strong)" strokeWidth="1" />
          </pattern>
        ))}
      </defs>
      {CRATES.map((crate) => {
        const shape = faces(crate);
        return (
          <g
            key={`${crate.x}-${crate.y}`}
            className="crate"
            style={{ ["--drift-delay" as string]: `${crate.delay}s` }}
          >
            {(["top", "right", "front"] as const).map((face) => (
              <g key={face}>
                <polygon points={shape[face]} fill="var(--canvas)" />
                <polygon
                  points={shape[face]}
                  fill={`url(#crate-${face})`}
                  stroke="var(--text-muted)"
                  strokeOpacity="0.7"
                  strokeWidth="1"
                  strokeLinejoin="round"
                />
              </g>
            ))}
          </g>
        );
      })}
    </svg>
  );
}
