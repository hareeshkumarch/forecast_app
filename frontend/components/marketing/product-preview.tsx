import { cn } from "@/lib/utils";

type Tone = "negative" | "warning" | "sand" | "positive" | "teal";

const DOT: Record<Tone, string> = {
  negative: "bg-negative",
  warning: "bg-warning",
  sand: "bg-sand",
  positive: "bg-positive",
  teal: "bg-teal",
};

const ROWS: { id: string; width: string; kind: Tone; status: Tone; selected?: boolean }[] = [
  { id: "SKU-142", width: "w-[46%]", kind: "negative", status: "warning" },
  { id: "SKU-139", width: "w-[56%]", kind: "negative", status: "negative", selected: true },
  { id: "SKU-138", width: "w-[40%]", kind: "warning", status: "sand" },
  { id: "SKU-135", width: "w-[50%]", kind: "teal", status: "positive" },
  { id: "SKU-131", width: "w-[34%]", kind: "sand", status: "sand" },
  { id: "SKU-127", width: "w-[44%]", kind: "warning", status: "positive" },
];

const PROPERTIES: { label: string; tone: Tone }[] = [
  { label: "Status", tone: "warning" },
  { label: "Error", tone: "negative" },
  { label: "Model", tone: "sand" },
  { label: "Coverage", tone: "positive" },
];

const NAVIGATION = ["w-16", "w-14", "w-24", "w-12"];
const ACTIVE = 2;

function Bar({ className }: { className: string }) {
  return <span className={cn("block h-1.5 rounded-full bg-border-strong", className)} />;
}

export function ProductPreview() {
  return (
    <div
      className="overflow-hidden rounded-panel border border-border bg-surface"
      role="img"
      aria-label="The forecast workspace: series on the left, the one selected open on the right"
    >
      <div className="grid grid-cols-1 md:grid-cols-[200px_minmax(0,1fr)] lg:grid-cols-[210px_minmax(0,1fr)_260px]">
        <div className="hidden border-r border-border p-3 md:block">
          <div className="flex items-center gap-2.5 px-2 py-1.5">
            <span className="size-4 rounded-[4px] bg-border-strong" />
            <Bar className="w-20" />
          </div>
          <div className="my-3 h-px bg-border" />
          {NAVIGATION.map((width, index) => (
            <div
              key={width}
              className={cn(
                "flex items-center gap-2.5 rounded-chip px-2 py-2",
                index === ACTIVE && "bg-surface-muted",
              )}
            >
              <span className="size-3 rounded-[3px] border border-border-strong" />
              <Bar className={cn(width, index === ACTIVE && "bg-text-muted")} />
            </div>
          ))}
          <div className="my-3 h-px bg-border" />
          <div className="px-2 py-1.5">
            <Bar className="w-12" />
          </div>
        </div>

        <div className="min-w-0">
          <div className="flex h-10 items-center gap-3 border-b border-border px-4">
            <Bar className="w-10" />
            <Bar className="w-8" />
            <Bar className="w-11" />
          </div>
          {ROWS.map((row) => (
            <div
              key={row.id}
              className={cn(
                "flex h-11 items-center gap-3 border-b border-border px-4 last:border-b-0",
                row.selected && "hatch",
              )}
            >
              <span className="flex size-4 shrink-0 items-center justify-center rounded-[4px] border border-border-strong bg-canvas">
                <span className={cn("size-1.5 rounded-[2px]", DOT[row.kind])} />
              </span>
              <span className="w-14 shrink-0 font-mono text-caption text-text-secondary">{row.id}</span>
              <Bar className={row.width} />
              <span className={cn("ml-auto size-2 shrink-0 rounded-full", DOT[row.status])} />
              <span className="size-6 shrink-0 rounded-full border border-border bg-surface-muted" />
            </div>
          ))}
        </div>

        <div className="hidden border-l border-border p-4 lg:block">
          <div className="flex items-center justify-between">
            <Bar className="w-16" />
            <div className="flex gap-1.5">
              <span className="size-4 rounded-[4px] bg-surface-muted" />
              <span className="size-4 rounded-[4px] bg-surface-muted" />
            </div>
          </div>
          <span className="mt-6 block h-2.5 w-3/4 rounded-full bg-border-strong" />
          <span className="mt-4 block h-1.5 w-full rounded-full bg-border" />
          <span className="mt-2 block h-1.5 w-2/3 rounded-full bg-border" />
          <div className="my-4 h-px bg-border-strong" />
          <dl className="space-y-4">
            {PROPERTIES.map((property) => (
              <div key={property.label} className="flex items-center justify-between">
                <dt className="text-caption text-text-secondary">{property.label}</dt>
                <dd className={cn("size-2 rounded-full", DOT[property.tone])} />
              </div>
            ))}
          </dl>
        </div>
      </div>
    </div>
  );
}
