import type { Config } from "tailwindcss";
import plugin from "tailwindcss/plugin";

const config: Config = {
  future: {
    hoverOnlyWhenSupported: true,
  },
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./hooks/**/*.{ts,tsx}",
    "./lib/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        canvas: "var(--canvas)",
        surface: "rgb(var(--surface-rgb) / <alpha-value>)",
        "surface-muted": "rgb(var(--surface-muted-rgb) / <alpha-value>)",
        border: "var(--border)",
        "border-strong": "var(--border-strong)",
        "control-border": "var(--control-border)",

        "text-primary": "var(--text-primary)",
        "text-secondary": "var(--text-secondary)",
        "text-muted": "rgb(var(--text-muted-rgb) / <alpha-value>)",

        accent: "var(--accent)",
        "accent-soft": "rgb(var(--accent-soft-rgb) / <alpha-value>)",
        "accent-hover": "var(--accent-hover)",
        "accent-border": "var(--accent-border)",
        "accent-disabled": "var(--accent-disabled)",
        "on-accent": "var(--on-accent)",

        navy: "var(--navy)",
        teal: "var(--teal)",
        gold: "var(--gold)",
        sand: "var(--sand)",

        positive: "var(--positive)",
        "positive-soft": "rgb(var(--positive-soft-rgb) / <alpha-value>)",
        "positive-border": "var(--positive-border)",
        negative: "var(--negative)",
        "negative-soft": "var(--negative-soft)",
        "negative-border": "var(--negative-border)",
        warning: "var(--warning)",
        "warning-soft": "var(--warning-soft)",
        "warning-border": "var(--warning-border)",
        overlay: "var(--overlay)",
      },
      borderRadius: {
        card: "0px",
        panel: "0px",
        input: "0px",
        chip: "0px",
        button: "0px",
      },
      spacing: {
        rail: "var(--rail-width)",
        insights: "var(--insights-width)",
        header: "var(--header-height)",
      },
      fontFamily: {
        sans: ["var(--font-geist-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        display: ["var(--font-geist-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["var(--font-geist-mono)", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      fontSize: {
        micro: ["11px", { lineHeight: "15px", letterSpacing: "0.05em" }],
        tag: ["9px", { lineHeight: "13px" }],
        caption: ["11.5px", { lineHeight: "16px" }],
        meta: ["12px", { lineHeight: "16px" }],
        body: ["13px", { lineHeight: "18px" }],
        subhead: ["14px", { lineHeight: "20px" }],
        title: ["16px", { lineHeight: "22px" }],
        heading: ["20px", { lineHeight: "26px" }],
        kpi: ["24px", { lineHeight: "30px" }],
        stat: ["clamp(1.75rem, 5.3vw, 2.125rem)", { lineHeight: "1.1", letterSpacing: "-0.03em" }],
      },
      boxShadow: {
        card: "var(--shadow-card)",
        popover: "var(--shadow-popover)",
      },
      transitionDuration: {
        fast: "120ms",
      },
      backgroundImage: {
        "queue-stripe":
          "repeating-linear-gradient(45deg, var(--accent) 0 6px, var(--accent-soft) 6px 12px)",
      },
      backgroundSize: {
        stripe: "18px 18px",
      },
      keyframes: {
        "toast-in": {
          from: { opacity: "0", transform: "translateY(8px) scale(0.98)" },
          to: { opacity: "1", transform: "translateY(0) scale(1)" },
        },
        "modal-progress": {
          from: { transform: "translateX(-100%)" },
          to: { transform: "translateX(400%)" },
        },
        "queue-stripe": {
          from: { backgroundPosition: "0 0" },
          to: { backgroundPosition: "18px 0" },
        },
      },
      animation: {
        "toast-in": "toast-in 160ms ease-out",
        "modal-progress": "modal-progress 1.4s ease-in-out infinite",
        "queue-stripe": "queue-stripe 0.9s linear infinite",
      },
    },
  },
  plugins: [
    plugin(({ addVariant }) => {
      addVariant("fine", "@media (pointer: fine)");
    }),
  ],
};

export default config;
