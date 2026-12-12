"use client";

import { useEffect, useRef, useState } from "react";

import { Field, Input } from "@/components/ui/primitives";

function read(text: string): number | null {
  if (text.trim() === "") return null;
  const parsed = Number(text);
  return Number.isFinite(parsed) ? parsed : null;
}

export function NumberField({
  label,
  hint,
  required,
  value,
  onCommit,
  min,
  max,
  step,
  whole = false,
  disabled = false,
  onCorrected,
}: {
  label: string;
  hint?: string;
  required?: boolean;
  value: number;
  onCommit: (next: number) => void;
  min: number;
  max: number;
  step?: number;
  whole?: boolean;
  disabled?: boolean;
  onCorrected?: (note: string | null) => void;
}) {
  const [text, setText] = useState(String(value));
  const [note, setNote] = useState<string | null>(null);
  const editing = useRef(false);

  useEffect(() => {
    if (!editing.current) setText(String(value));
  }, [value]);

  const range = `${whole ? "a whole number" : "a number"} from ${min} to ${max}`;
  const fits = (candidate: number) =>
    candidate >= min && candidate <= max && (!whole || Number.isInteger(candidate));

  const typed = read(text);
  const outOfRange = typed !== null && !fits(typed) ? `Use ${range}.` : undefined;

  function handleChange(raw: string) {
    setText(raw);
    if (note !== null) {
      setNote(null);
      onCorrected?.(null);
    }
    const next = read(raw);
    if (next !== null && fits(next) && next !== value) onCommit(next);
  }

  function handleBlur() {
    editing.current = false;
    if (typed !== null && fits(typed)) {
      setText(String(typed));
      return;
    }

    const settled =
      typed === null ? value : Math.min(max, Math.max(min, whole ? Math.round(typed) : typed));
    const said =
      typed === null
        ? `Enter ${range}. Kept ${settled}.`
        : `Use ${range}. Set to ${settled}.`;
    if (settled !== value) onCommit(settled);
    setText(String(settled));
    setNote(said);
    onCorrected?.(said);
  }

  return (
    <Field label={label} hint={hint} required={required} error={note ?? outOfRange}>
      <Input
        type="number"
        inputMode={whole ? "numeric" : "decimal"}
        min={min}
        max={max}
        step={step ?? (whole ? 1 : "any")}
        disabled={disabled}
        value={text}
        onFocus={() => {
          editing.current = true;
        }}
        onChange={(event) => handleChange(event.target.value)}
        onBlur={handleBlur}
      />
    </Field>
  );
}
