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
  return <span className={cn("block h-[5px] rounded-full bg-border-strong opacity-60", className)} />;
}

export function ProductPreview() {
  return (
    <div
      className="overflow-hidden rounded-panel border border-border bg-surface"
      role="img"
      aria-label="The forecast workspace: series on the left, the one selected open on the right"
    >
      <div className="grid grid-cols-1 md:grid-cols-[175px_minmax(0,1fr)] lg:grid-cols-[175px_minmax(0,1fr)_245px]">
        <div className="hidden border-r border-border p-2.5 md:block">
          <div className="flex h-[26px] items-center gap-2.5 px-2">
            <span className="size-3.5 rounded-[3px] bg-border-strong opacity-70" />
            <Bar className="w-14" />
          </div>
          <div className="mx-0 my-2.5 h-px bg-border-strong opacity-70" />
          <div className="space-y-1.5">
            {NAVIGATION.map((width, index) => (
              <div
                key={width}
                className={cn(
                  "flex h-[22px] items-center gap-2.5 rounded-chip px-2",
                  index === ACTIVE && "bg-surface-muted",
                )}
              >
                <span className="size-2.5 rounded-[2px] bg-border-strong opacity-70" />
                <Bar className={cn(width, index === ACTIVE && "bg-text-muted")} />
              </div>
            ))}
          </div>
          <div className="my-2.5 h-px bg-border-strong opacity-70" />
          <div className="flex h-[22px] items-center px-2">
            <Bar className="w-12" />
          </div>
        </div>

        <div className="min-w-0">
          <div className="flex h-[35px] items-center gap-3 border-b border-border px-3.5">
            <Bar className="w-9" />
            <Bar className="w-7" />
            <Bar className="w-10" />
          </div>
          {ROWS.map((row) => (
            <div
              key={row.id}
              className={cn(
                "flex h-[31px] items-center gap-2.5 border-b border-border px-3.5 last:border-b-0",
                row.selected && "hatch",
              )}
            >
              <span className="flex size-2.5 shrink-0 items-center justify-center rounded-[2px] border border-border-strong bg-canvas">
                <span className={cn("size-1 rounded-[1px]", DOT[row.kind])} />
              </span>
              <span className="w-12 shrink-0 font-mono text-[10px] text-text-secondary">{row.id}</span>
              <Bar className={row.width} />
              <span className={cn("ml-auto size-[7px] shrink-0 rounded-full", DOT[row.status])} />
              <span className="size-[18px] shrink-0 rounded-full bg-surface-muted" />
            </div>
          ))}
        </div>

        <div className="hidden border-l border-border px-3.5 lg:block">
          <div className="flex h-[35px] items-center justify-between">
            <Bar className="w-[70px]" />
            <div className="flex gap-1.5">
              <span className="size-3.5 rounded-[3px] bg-surface-muted" />
              <span className="size-3.5 rounded-[3px] bg-surface-muted" />
            </div>
          </div>
          <span className="mt-2 block h-[7px] w-[110px] max-w-full rounded-full bg-border-strong" />
          <span className="mt-3.5 block h-[5px] w-full rounded-full bg-surface-muted" />
          <span className="mt-1.5 block h-[5px] w-3/4 rounded-full bg-surface-muted" />
          <div className="my-4 h-px bg-border-strong opacity-70" />
          <dl className="space-y-[17px] pb-4">
            {PROPERTIES.map((property) => (
              <div key={property.label} className="flex items-center justify-between">
                <dt className="text-[10.5px] text-text-secondary">{property.label}</dt>
                <dd className={cn("size-[7px] rounded-full", DOT[property.tone])} />
              </div>
            ))}
          </dl>
        </div>
      </div>
    </div>
  );
}
