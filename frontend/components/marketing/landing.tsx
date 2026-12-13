import { ArrowRight } from "lucide-react";
import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";

import { AppLink } from "@/components/marketing/app-link";
import { ForecastArtwork } from "@/components/marketing/forecast-artwork";
import { Mark } from "@/components/marketing/mark";
import { ThemeToggle } from "@/components/marketing/theme-toggle";
import { cn } from "@/lib/utils";

const FEATURES: { title: string; body: string; figure: ReactNode }[] = [
  {
    title: "Connected data",
    body: "Upload a spreadsheet, or schedule imports from Google Sheets or your database.",
    figure: <SourceDots />,
  },
  {
    title: "Model selection",
    body: "Compare models on past sales. See which one had the lowest error and how the others scored.",
    figure: <ModelBars />,
  },
  {
    title: "Accuracy you can check",
    body: "Check forecasts against sales to spot products with repeated overestimates or shortfalls.",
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
          className="page-shell flex h-[var(--nav-height)] items-center justify-between gap-1.5 max-[360px]:gap-0.5 max-[360px]:[--shell-gutter:10px] sm:gap-4"
        >
          <Link href="/" className="flex shrink-0 items-center gap-1.5 whitespace-nowrap sm:gap-2.5" aria-label="Forecast Hub home">
            <Mark size={18} />
            <span className="text-[11px] font-bold uppercase tracking-[0.06em] sm:text-[13px]">Forecast Hub</span>
          </Link>
          <div className="flex shrink-0 items-center gap-0.5 whitespace-nowrap sm:gap-3">
            <ThemeToggle />
            <AppLink
              href="/signin"
              className="inline-flex h-11 items-center px-1.5 text-[12px] text-text-secondary transition-colors hover:text-text-primary fine:h-8 max-[360px]:px-1 sm:px-2"
            >
              Sign in
            </AppLink>
            <AppLink
              href={SIGN_UP}
              className="inline-flex h-11 items-center rounded-button border border-border-strong px-2 text-[11px] font-medium transition-colors hover:border-text-muted hover:bg-surface-muted fine:h-8 max-[360px]:px-1 sm:px-3 sm:text-[12px]"
            >
              Request access
            </AppLink>
          </div>
        </nav>
      </header>

      <main id="main-content">
        <section>
          <div className="page-shell relative grid items-center gap-5 py-12 sm:gap-12 sm:py-16 lg:grid-cols-[minmax(0,3fr)_minmax(0,4fr)] lg:gap-10 lg:py-20 xl:gap-16">
            <div className="min-w-0 max-w-[34rem]">
              {/* The headline is the largest thing on the page, so it is there in the first
                  paint. Fading it in from nothing held that paint back on slow phones. */}
              <h1 className="text-balance text-[clamp(2.25rem,3.3vw,3rem)] font-medium leading-[1.1] tracking-[-0.035em] max-[360px]:text-[31px]">
                Forecast demand. Plan what to order.
              </h1>
              <p
                className="rise-in mt-6 max-w-[27rem] text-[16px] leading-[1.6] text-text-secondary"
                style={delay(80)}
              >
                Compare forecasts against past sales and see how much demand could vary
                before you place your next order.
              </p>
              <div className="rise-in mt-8" style={delay(160)}>
                <AppLink
                  href={SIGN_UP}
                  className="group inline-flex min-h-11 items-center gap-2 rounded-button bg-accent px-5 text-[13px] text-on-accent transition-colors hover:bg-accent-hover fine:min-h-[38px]"
                >
                  Request access
                  <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden />
                </AppLink>
              </div>
            </div>
            <ForecastArtwork />
          </div>
        </section>

        <section aria-labelledby="features-heading" className="border-t border-border">
          <div className="page-shell py-12 sm:py-16">
            <p className="eyebrow">Built for planners</p>
            <h2
              id="features-heading"
              className="mt-5 text-[clamp(1.75rem,3vw,2.25rem)] font-medium leading-[1.18] tracking-[-0.03em]"
            >
              Fewer spreadsheets.
              <br />
              Better orders.
            </h2>

            <div className="mt-9 grid border border-border md:grid-cols-3">
              {FEATURES.map((feature, index) => (
                <article
                  key={feature.title}
                  className={cn(
                    "px-7 py-[22px] sm:py-7",
                    index > 0 && "border-t border-border md:border-l md:border-t-0",
                  )}
                >
                  <div className="flex h-28 items-center justify-center rounded-card border border-border bg-surface/40 px-6">
                    {feature.figure}
                  </div>
                  <h3 className="mt-7 text-[15px] font-medium">{feature.title}</h3>
                  <p className="mt-2.5 text-[14px] leading-[1.6] text-text-secondary">{feature.body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section aria-labelledby="closing-heading" className="border-t border-border">
          <div className="page-shell py-14 text-center sm:py-20">
            <h2
              id="closing-heading"
              className="mx-auto max-w-[17ch] text-balance text-[clamp(2.25rem,4vw,3rem)] font-medium leading-[1.15] tracking-[-0.03em]"
            >
              Ready to forecast with your own data?
            </h2>
            <p className="mx-auto mt-5 max-w-[46ch] text-[15px] leading-[1.6] text-text-secondary">
              An admin reviews each request.
              <br />
              No credit card or sales call required.
            </p>
            <AppLink
              href={SIGN_UP}
              className="group mt-10 inline-flex h-[46px] items-center gap-2 rounded-button border border-border-strong px-7 text-[13px] font-medium transition-colors hover:border-text-muted hover:bg-surface-muted"
            >
              Request access
              <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" aria-hidden />
            </AppLink>
          </div>
        </section>
      </main>

      <footer className="border-t border-border">
        <div className="page-shell flex flex-wrap items-center justify-between gap-4 py-8 text-caption text-text-muted">
          <span>© {new Date().getFullYear()} Forecast Hub</span>
          <div className="flex gap-5">
            <AppLink href="/signin" className="transition-colors hover:text-text-primary">
              Sign in
            </AppLink>
            <AppLink href="/dashboard" className="transition-colors hover:text-text-primary">
              Open workspace
            </AppLink>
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
      <span className="block h-1.5 w-full rounded-full bg-navy opacity-40" />
      <span className="block h-1.5 w-[76%] rounded-full bg-navy opacity-60" />
      <span className="block h-1.5 w-[50%] rounded-full bg-navy opacity-80" />
      <span className="block h-1.5 w-[25%] rounded-full bg-gold" />
    </div>
  );
}

function SourceDots() {
  return (
    <div className="flex w-full items-start justify-between px-4" aria-hidden>
      {["sheet", "database", "upload"].map((source) => (
        <div key={source} className="flex flex-col items-center gap-3">
          <span className="size-7 rounded-full bg-navy" />
          <span className="h-1 w-8 rounded-full bg-gold" />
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
