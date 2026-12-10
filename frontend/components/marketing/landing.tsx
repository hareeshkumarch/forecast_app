import { ArrowRight } from "lucide-react";
import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";

import { Crates } from "@/components/marketing/crates";
import { Mark } from "@/components/marketing/mark";
import { ProductPreview } from "@/components/marketing/product-preview";
import { ThemeToggle } from "@/components/marketing/theme-toggle";
import { cn } from "@/lib/utils";

const FEATURES: { title: string; body: string; figure: ReactNode }[] = [
  {
    title: "Model selection",
    body: "Ten candidate models compete on weeks they never saw. The lowest error wins, and every score stays on the page.",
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

export function Landing() {
  return (
    <div className="min-h-screen bg-canvas text-text-primary">
      <a href="#main-content" className="skip-link">
        Skip to content
      </a>

      <header className="sticky top-0 z-40 border-b border-border bg-canvas">
        <nav
          aria-label="Primary"
          className="page-shell flex h-[var(--nav-height)] items-center justify-between gap-4"
        >
          <Link href="/" className="flex items-center gap-2.5" aria-label="Forecast Hub home">
            <Mark size={20} />
            <span className="text-[13px] font-semibold uppercase tracking-[0.14em]">Forecast Hub</span>
          </Link>
          <div className="flex items-center gap-1 sm:gap-2">
            <ThemeToggle />
            <Link
              href="/signin"
              className="inline-flex h-9 items-center px-2.5 text-[13px] text-text-secondary transition-colors hover:text-text-primary"
            >
              Log in
            </Link>
            <Link
              href="/signin"
              className="inline-flex h-9 items-center rounded-[3px] border border-border-strong px-3.5 text-[13px] font-medium transition-colors hover:border-text-muted hover:bg-surface-muted"
            >
              Sign up
            </Link>
          </div>
        </nav>
      </header>

      <main id="main-content">
        <section className="relative overflow-hidden">
          <Crates className="pointer-events-none absolute -top-6 right-[max(1.5rem,calc(50%-580px))] hidden w-[360px] lg:block xl:w-[400px]" />

          <div className="page-shell relative pb-16 pt-16 sm:pt-24 lg:pb-20">
            <div className="max-w-[38rem]">
              <h1
                className="rise-in text-balance text-[clamp(2.3rem,5.4vw,3.2rem)] font-medium leading-[1.08] tracking-[-0.035em]"
                style={delay(0)}
              >
                Demand forecasting for teams that plan ahead
              </h1>
              <p
                className="rise-in mt-6 max-w-[42ch] text-[15px] leading-[1.6] text-text-secondary"
                style={delay(80)}
              >
                Built for planners who answer to a number. Upload sales history, compare models on
                weeks they never saw, and order against a range you can question.
              </p>
              <div className="rise-in mt-10 flex flex-wrap items-center gap-x-6 gap-y-4" style={delay(160)}>
                <Link
                  href="/signin"
                  className="group inline-flex h-10 items-center gap-2 rounded-[3px] bg-accent px-5 text-[13px] font-medium text-on-accent transition-colors hover:bg-accent-hover"
                >
                  Get started free
                  <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden />
                </Link>
                <Link
                  href="/dashboard"
                  className="text-[13px] text-text-secondary underline-offset-4 transition-colors hover:text-text-primary hover:underline"
                >
                  Explore the live workspace
                </Link>
              </div>
            </div>
          </div>

          <div className="page-shell relative pb-24">
            <div className="rise-in" style={delay(240)}>
              <ProductPreview />
            </div>
          </div>
        </section>

        <section aria-labelledby="features-heading" className="border-t border-border">
          <div className="page-shell py-20 sm:py-24">
            <p className="eyebrow">Built for planners</p>
            <h2
              id="features-heading"
              className="mt-5 text-[clamp(1.9rem,4vw,2.4rem)] font-medium leading-[1.12] tracking-[-0.03em]"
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
                  <div className="flex h-28 items-center justify-center rounded-card border border-border bg-surface px-6">
                    {feature.figure}
                  </div>
                  <h3 className="mt-7 text-[15px] font-medium tracking-[-0.01em]">{feature.title}</h3>
                  <p className="mt-2.5 text-[13px] leading-[1.65] text-text-secondary">{feature.body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section aria-labelledby="closing-heading" className="border-t border-border">
          <div className="page-shell py-24 text-center sm:py-28">
            <h2
              id="closing-heading"
              className="mx-auto max-w-[17ch] text-balance text-[clamp(2rem,5vw,3rem)] font-medium leading-[1.1] tracking-[-0.035em]"
            >
              Your demand isn&apos;t going to forecast itself.
            </h2>
            <p className="mx-auto mt-5 max-w-[44ch] text-[13px] leading-[1.6] text-text-secondary">
              Upload a spreadsheet and read a backtested forecast in about a minute. No setup call,
              no model to tune.
            </p>
            <Link
              href="/signin"
              className="group mt-10 inline-flex h-12 items-center gap-2 rounded-[3px] border border-border-strong px-7 text-[13px] font-medium transition-colors hover:border-text-muted hover:bg-surface-muted"
            >
              Start forecasting now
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
              Live workspace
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
          className="hatch flex-1 rounded-[2px] border border-border-strong"
          style={{ height: `${height}%` }}
        />
      ))}
    </div>
  );
}
