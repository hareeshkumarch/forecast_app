import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

const FONT_SIZES = ["micro", "tag", "caption", "meta", "body", "subhead", "title", "heading", "kpi", "stat"];

const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [{ text: FONT_SIZES }],
      "bg-image": [{ bg: ["queue-stripe"] }],
      "bg-size": [{ bg: ["stripe"] }],
    },
  },
});

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
