import { ArrowRight } from "lucide-react";
import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";

import { Crates } from "@/components/marketing/crates";
import { ForecastArtwork } from "@/components/marketing/forecast-artwork";
import { Mark } from "@/components/marketing/mark";
import { ThemeToggle } from "@/components/marketing/theme-toggle";
import { cn } from "@/lib/utils";

const FEATURES: { title: string; body: string; figure: ReactNode }[] = [
  {
    title: "Model selection",
    body: "Statistical and machine-learning models compete on weeks they never saw. The lowest error wins, and every score stays on the page.",
    figure: <ModelBars />,
  },
  {
    title: "Connected data",
    body: "Upload a spreadsheet or connect Google Sheets and your database. Imports run on a schedule, and every version is kept.",
    figure: <SourceDots />,
  },
  {
    title: "Accuracy you can check",
    body: "Each forecast is scored against what actually sold. Error, bias and coverage — numbers that change an order.",
    figure: <HatchedColumns />,
  },
];

const SIGN_UP = "/signin?mode=signup";

export function Landing() {
  return (
    <div className="min-h-screen bg-canvas text-text-primary">
      <a href="#main-content" className="skip-link">
        Skip to content
      </a>

      <header className="sticky top-0 z-40 border-b border-border bg-canvas">
        <nav
          aria-label="Primary"
          className="page-shell flex h-[var(--nav-height)] items-center justify-between gap-1.5 sm:gap-4"
        >
          <Link href="/" className="flex shrink-0 items-center gap-1.5 whitespace-nowrap sm:gap-2.5" aria-label="Forecast Hub home">
            <Mark size={18} />
            <span className="text-[11px] font-bold uppercase tracking-[0.06em] sm:text-[13px]">Forecast Hub</span>
          </Link>
          <div className="flex shrink-0 items-center gap-0.5 whitespace-nowrap sm:gap-3">
            <ThemeToggle />
            <Link
              href="/signin"
              className="inline-flex h-11 items-center px-1.5 text-[12px] text-text-secondary transition-colors hover:text-text-primary fine:h-8 sm:px-2"
            >
              Log in
            </Link>
            <Link
              href={SIGN_UP}
              className="inline-flex h-11 items-center rounded-button border border-border-strong px-2 text-[12px] font-medium transition-colors hover:border-text-muted hover:bg-surface-muted fine:h-8 sm:px-3"
            >
              Sign up
            </Link>
          </div>
        </nav>
      </header>

      <main id="main-content">
        <section className="relative overflow-hidden">
          <Crates className="pointer-events-none absolute right-[max(74px,calc(50%-526px))] top-[-350px] hidden w-[380px] opacity-20 lg:block xl:w-[420px]" />

          <div className="page-shell relative grid items-center gap-9 pb-14 pt-12 sm:gap-12 sm:py-16 lg:grid-cols-[minmax(0,3fr)_minmax(0,4fr)] lg:gap-10 lg:py-20 xl:gap-16">
            <div className="min-w-0 max-w-[34rem]">
              <h1
                className="rise-in text-balance text-[clamp(2.25rem,3.3vw,3rem)] font-medium leading-[1.1] tracking-[-0.035em]"
                style={delay(0)}
              >
                Demand forecasting for teams that plan ahead
              </h1>
              <p
                className="rise-in mt-6 max-w-[23rem] text-[14px] leading-[1.65] text-text-secondary"
                style={delay(80)}
              >
                Purpose-built for demand planners. Forecast, compare, and order against demand
                without living in spreadsheets.
              </p>
              <div className="rise-in mt-8" style={delay(160)}>
                <Link
                  href={SIGN_UP}
                  className="group inline-flex min-h-11 items-center gap-2 rounded-button bg-accent px-5 text-[13px] text-on-accent transition-colors hover:bg-accent-hover fine:min-h-[38px]"
                >
                  Request access
                  <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden />
                </Link>
              </div>
            </div>
            <ForecastArtwork />
          </div>
        </section>

        <section aria-labelledby="features-heading" className="border-t border-border">
          <div className="page-shell py-20 sm:py-24">
            <p className="eyebrow">Built for planners</p>
            <h2
              id="features-heading"
              className="mt-5 text-[clamp(1.75rem,3vw,2.25rem)] font-medium leading-[1.18] tracking-[-0.03em]"
            >
              Fewer spreadsheets.
              <br />
              Better orders.
            </h2>

            <div className="mt-14 grid border border-border md:grid-cols-3">
              {FEATURES.map((feature, index) => (
                <article
                  key={feature.title}
                  className={cn(
                    "p-7",
                    index > 0 && "border-t border-border md:border-l md:border-t-0",
                  )}
                >
                  <div className="flex h-28 items-center justify-center rounded-card border border-border bg-surface/40 px-6">
                    {feature.figure}
                  </div>
                  <h3 className="mt-7 text-[14px] font-medium">{feature.title}</h3>
                  <p className="mt-2.5 text-[12.5px] leading-[1.6] text-text-secondary">{feature.body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section aria-labelledby="closing-heading" className="border-t border-border">
          <div className="page-shell py-24 text-center sm:py-28">
            <h2
              id="closing-heading"
              className="mx-auto max-w-[17ch] text-balance text-[clamp(2.25rem,4vw,3rem)] font-medium leading-[1.15] tracking-[-0.03em]"
            >
              Your demand isn&apos;t going to forecast itself.
            </h2>
            <p className="mx-auto mt-5 max-w-[40ch] text-[13px] leading-[1.6] text-text-secondary">
              Request an account and an administrator approves it.
              <br />
              From there, two minutes to upload. No credit card. No sales call.
            </p>
            <Link
              href={SIGN_UP}
              className="group mt-10 inline-flex h-[46px] items-center gap-2 rounded-button border border-border-strong px-7 text-[13px] font-medium transition-colors hover:border-text-muted hover:bg-surface-muted"
            >
              Request access
              <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden />
            </Link>
          </div>
        </section>
      </main>

      <footer className="border-t border-border">
        <div className="page-shell flex flex-wrap items-center justify-between gap-4 py-8 text-caption text-text-muted">
          <span>© {new Date().getFullYear()} Forecast Hub</span>
          <div className="flex gap-5">
            <Link href="/signin" className="transition-colors hover:text-text-primary">
              Sign in
            </Link>
            <Link href="/dashboard" className="transition-colors hover:text-text-primary">
              Open workspace
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}

function delay(ms: number): CSSProperties {
  return { ["--rise-delay" as string]: `${ms}ms` };
}

function ModelBars() {
  return (
    <div className="w-full space-y-2" aria-hidden>
      <span className="block h-1.5 w-full rounded-full bg-negative" />
      <span className="block h-1.5 w-[76%] rounded-full bg-warning" />
      <span className="block h-1.5 w-[50%] rounded-full bg-sand" />
      <span className="block h-1.5 w-[25%] rounded-full bg-positive" />
    </div>
  );
}

function SourceDots() {
  return (
    <div className="flex w-full items-start justify-between px-4" aria-hidden>
      {["bg-teal", "bg-warning", "bg-positive"].map((tone) => (
        <div key={tone} className="flex flex-col items-center gap-3">
          <span className={cn("size-7 rounded-full", tone)} />
          <span className="h-1 w-8 rounded-full bg-border-strong" />
        </div>
      ))}
    </div>
  );
}

function HatchedColumns() {
  return (
    <div className="flex h-14 w-full items-end justify-between gap-1.5 px-2" aria-hidden>
      {[38, 62, 46, 82, 58, 70, 92].map((height) => (
        <span
          key={height}
          className="hatch flex-1 border border-border-strong"
          style={{ height: `${height}%` }}
        />
      ))}
    </div>
  );
}
