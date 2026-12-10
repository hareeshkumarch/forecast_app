"use client";

import { Clock, ShieldX } from "lucide-react";
import type { FormEvent, ReactNode } from "react";
import { useEffect, useState } from "react";

import { Mark } from "@/components/marketing/mark";
import { Button, Skeleton } from "@/components/ui/primitives";
import { signInWithEmail, signInWithGoogle, signOut, signUpWithEmail } from "@/lib/supabase";
import { cn } from "@/lib/utils";
import { useAuth } from "@/stores/auth-store";

export function SignInGate({ children }: { children: ReactNode }) {
  const { user, ready, configured } = useAuth();

  if (!configured || user) return <>{children}</>;

  if (!ready) {
    return (
      <div className="mx-auto w-full max-w-[1400px] px-4 py-6 sm:px-6">
        <Skeleton className="h-5 w-48" />
        <Skeleton className="mt-3 h-40 w-full" />
      </div>
    );
  }

  return <SignInPrompt />;
}

function GoogleMark({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden className="shrink-0">
      <path
        fill="#4285F4"
        d="M45.12 24.5c0-1.56-.14-3.06-.4-4.5H24v8.51h11.84c-.51 2.75-2.06 5.08-4.39 6.64v5.52h7.11c4.16-3.83 6.56-9.47 6.56-16.17z"
      />
      <path
        fill="#34A853"
        d="M24 46c5.94 0 10.92-1.97 14.56-5.33l-7.11-5.52c-1.97 1.32-4.49 2.1-7.45 2.1-5.73 0-10.58-3.87-12.31-9.07H4.34v5.7C7.96 41.07 15.4 46 24 46z"
      />
      <path
        fill="#FBBC05"
        d="M11.69 28.18c-.44-1.32-.69-2.73-.69-4.18s.25-2.86.69-4.18v-5.7H4.34C2.85 17.09 2 20.45 2 24s.85 6.91 2.34 9.88l7.35-5.7z"
      />
      <path
        fill="#EA4335"
        d="M24 10.75c3.23 0 6.13 1.11 8.41 3.29l6.31-6.31C34.91 4.18 29.93 2 24 2 15.4 2 7.96 6.93 4.34 14.12l7.35 5.7c1.73-5.2 6.58-9.07 12.31-9.07z"
      />
    </svg>
  );
}

type Mode = "signin" | "signup";

const MODES: Record<Mode, { label: string; submit: string }> = {
  signin: { label: "Sign in", submit: "Sign In" },
  signup: { label: "Sign up", submit: "Sign Up" },
};

function requestedMode(): Mode {
  if (typeof window === "undefined") return "signin";
  return new URLSearchParams(window.location.search).get("mode") === "signup" ? "signup" : "signin";
}

const CONTROL = cn(
  "inline-flex w-full items-center justify-center rounded-button text-[14px] font-medium",
  "transition-colors duration-fast focus-visible:outline focus-visible:outline-2",
  "focus-visible:outline-offset-2 focus-visible:outline-accent disabled:pointer-events-none disabled:opacity-60",
);

const FIELD = cn(
  "h-10 w-full rounded-input border border-border-strong bg-transparent px-3.5 text-[14px] text-text-primary",
  "placeholder:text-text-secondary transition-colors duration-fast",
  "focus:border-text-muted focus:outline-none focus-visible:ring-1 focus-visible:ring-text-muted",
);

export function SignInPrompt() {
  const [mode, setMode] = useState<Mode>(requestedMode);
  const [busy, setBusy] = useState<"google" | "email" | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [confirmTo, setConfirmTo] = useState<string | null>(null);

  async function startGoogle() {
    setBusy("google");
    setFailed(null);
    try {
      await signInWithGoogle();
    } catch (error) {
      setBusy(null);
      setFailed(error instanceof Error ? error.message : "Sign-in could not be started.");
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const email = String(form.get("email") ?? "").trim();
    const password = String(form.get("password") ?? "");
    setBusy("email");
    setFailed(null);
    try {
      if (mode === "signin") {
        await signInWithEmail(email, password);
      } else if ((await signUpWithEmail(email, password)).needsConfirmation) {
        setConfirmTo(email);
      }
    } catch (error) {
      setFailed(error instanceof Error ? error.message : "That did not work. Try again.");
    } finally {
      setBusy(null);
    }
  }

  function choose(next: Mode) {
    setMode(next);
    setFailed(null);
  }

  return (
    <AuthScreen>
      <h1 className="sr-only">Sign in to Forecast Hub</h1>
      <div className="flex items-center gap-2.5">
        <Mark size={20} />
        <span className="text-[15px] font-bold uppercase tracking-[0.06em] text-text-primary">
          Forecast Hub
        </span>
      </div>
      <p className="mt-5 text-[14px] text-text-secondary">Forecast, compare and plan against demand</p>

      {confirmTo ? (
        <div className="mt-9" role="status">
          <p className="text-[14px] font-medium text-text-primary">Check your inbox</p>
          <p className="mt-2 text-[13px] leading-relaxed text-text-secondary">
            We sent a confirmation link to <span className="text-text-primary">{confirmTo}</span>.
            Open it to finish creating your account. New accounts are reviewed before they can see
            anything, and you will be told when yours is approved.
          </p>
          <button
            type="button"
            onClick={() => {
              setConfirmTo(null);
              choose("signin");
            }}
            className={cn(CONTROL, "mt-6 h-10 border border-border-strong hover:bg-surface-muted")}
          >
            Back to sign in
          </button>
        </div>
      ) : (
        <>
          <button
            type="button"
            onClick={() => void startGoogle()}
            disabled={busy !== null}
            className={cn(
              CONTROL,
              "mt-8 h-11 gap-3 border border-text-muted/70 text-[15px] text-text-primary hover:bg-surface-muted",
            )}
          >
            <GoogleMark />
            {busy === "google" ? "Opening Google…" : "Continue with Google"}
          </button>

          <div className="my-8 flex items-center gap-4" aria-hidden>
            <span className="h-px flex-1 bg-border-strong" />
            <span className="text-[12px] uppercase text-text-secondary">or</span>
            <span className="h-px flex-1 bg-border-strong" />
          </div>

          <div
            role="group"
            aria-label="Account"
            className="grid h-11 grid-cols-2 gap-1 rounded-button bg-surface-muted p-1"
          >
            {(Object.keys(MODES) as Mode[]).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={mode === option}
                onClick={() => choose(option)}
                className={cn(
                  "rounded-button text-[14px] font-medium transition-colors duration-fast",
                  mode === option
                    ? "bg-canvas text-text-primary"
                    : "text-text-secondary hover:text-text-primary",
                )}
              >
                {MODES[option].label}
              </button>
            ))}
          </div>

          <form className="mt-6" onSubmit={(event) => void submit(event)}>
            <label htmlFor="auth-email" className="block text-[13px] font-medium text-text-primary">
              Email
            </label>
            <input
              id="auth-email"
              name="email"
              type="email"
              required
              autoComplete="email"
              placeholder="you@example.com"
              className={cn(FIELD, "mt-2.5")}
            />
            <label
              htmlFor="auth-password"
              className="mt-5 block text-[13px] font-medium text-text-primary"
            >
              Password
            </label>
            <input
              id="auth-password"
              name="password"
              type="password"
              required
              minLength={mode === "signup" ? 6 : undefined}
              autoComplete={mode === "signup" ? "new-password" : "current-password"}
              placeholder="••••••••"
              className={cn(FIELD, "mt-2.5")}
            />
            <button
              type="submit"
              disabled={busy !== null}
              className={cn(CONTROL, "mt-4 h-10 bg-accent text-on-accent hover:bg-accent-hover")}
            >
              {busy === "email" ? "One moment…" : MODES[mode].submit}
            </button>
          </form>
        </>
      )}

      {failed ? (
        <p className="mt-4 text-caption text-negative" role="alert">
          {failed}
        </p>
      ) : null}
    </AuthScreen>
  );
}

function AuthScreen({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-[100dvh] w-full items-center justify-center bg-canvas px-5 py-12">
      <div className="w-full max-w-[32.5rem] rounded-card border border-border-strong bg-canvas p-8 sm:p-10">
        {children}
        <p className="mt-10 text-[13px] text-text-secondary">© {new Date().getFullYear()} Forecast Hub</p>
      </div>
    </div>
  );
}

export function AwaitingApproval({ email }: { email: string | null }) {
  return (
    <AuthScreen>
      <span className="inline-flex h-9 w-9 items-center justify-center rounded-input bg-warning-soft">
        <Clock className="h-4 w-4 text-warning" aria-hidden />
      </span>
      <h1 className="mt-5 text-[1.35rem] font-semibold leading-tight tracking-[-0.02em] text-text-primary">
        Waiting for approval
      </h1>
      <p className="mt-2 text-meta leading-relaxed text-text-secondary">
        {email ? (
          <>
            <span className="font-medium text-text-primary">{email}</span> has been sent to an
            administrator.
          </>
        ) : (
          "Your account has been sent to an administrator."
        )}{" "}
        This page lets you in by itself the moment it is approved — you do not need to reload it,
        and you do not need to keep it open.
      </p>
      <SecondaryAction label="Sign out" />
    </AuthScreen>
  );
}

export function AccessRefused({ reason }: { reason?: string }) {
  return (
    <AuthScreen>
      <span className="inline-flex h-9 w-9 items-center justify-center rounded-input bg-negative-soft">
        <ShieldX className="h-4 w-4 text-negative" aria-hidden />
      </span>
      <h1 className="mt-5 text-[1.35rem] font-semibold leading-tight tracking-[-0.02em] text-text-primary">
        No access to this workspace
      </h1>
      <p className="mt-2 text-meta leading-relaxed text-text-secondary">
        {reason ??
          "This account was not approved. If that is unexpected, ask whoever runs this deployment — signing in again will not change it."}
      </p>
      {reason ? (
        <p className="mt-2 text-caption leading-relaxed text-text-muted">
          Signing in again with the same account will not change this. If you have another one that
          should have access, sign out and use it.
        </p>
      ) : null}
      <SecondaryAction label="Sign out" />
    </AuthScreen>
  );
}

function SecondaryAction({ label }: { label: string }) {
  return (
    <Button
      variant="secondary"
      onClick={() => void signOut().then(() => window.location.assign("/signin"))}
      className="mt-6 w-full justify-center"
    >
      {label}
    </Button>
  );
}

function GateSkeleton() {
  return (
    <div className="mx-auto w-full max-w-[1400px] px-4 py-6 sm:px-6">
      <Skeleton className="h-5 w-48" />
      <Skeleton className="mt-3 h-40 w-full" />
    </div>
  );
}


export function NotConfiguredBanner() {
  return (
    <div
      role="status"
      className="border-b border-warning-border bg-warning-soft px-4 py-2 text-caption text-text-primary"
    >
      <details className="mx-auto max-w-[1800px]">
        <summary className="cursor-pointer font-medium">
          Sign-in is not configured. <span className="font-normal text-text-secondary">View setup details</span>
        </summary>
        <p className="mt-2 max-w-[90ch] text-text-secondary">
          NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY were missing when it was
          compiled. Set them and redeploy without the build cache — they are baked in at build
          time, so setting them alone changes nothing.
        </p>
      </details>
    </div>
  );
}


export function SignInScreen() {
  const { user, ready, configured } = useAuth();

  useEffect(() => {
    if (!configured || (ready && user)) window.location.replace("/dashboard");
  }, [configured, ready, user]);

  if (!ready || user) return <GateSkeleton />;
  return <SignInPrompt />;
}
