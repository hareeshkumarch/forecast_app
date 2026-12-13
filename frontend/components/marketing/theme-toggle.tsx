"use client";

import { Moon, Sun } from "lucide-react";

import { usePreferencesSync } from "@/hooks/use-preferences-sync";
import { usePrefsStore } from "@/stores/prefs-store";

export function ThemeToggle() {
  const toggleTheme = usePrefsStore((state) => state.toggleTheme);

  // The landing page has no app providers around it, so the control that changes the theme
  // is also what loads the saved one and follows the system and other tabs.
  usePreferencesSync();

  return (
    <button
      type="button"
      onClick={toggleTheme}
      title="Switch between light and dark"
      aria-label="Switch between light and dark"
      className="inline-flex size-9 shrink-0 items-center justify-center rounded-button text-text-secondary transition-colors hover:bg-surface-muted hover:text-text-primary"
    >
      <Sun className="theme-icon-light size-4" strokeWidth={1.8} aria-hidden />
      <Moon className="theme-icon-dark size-4" strokeWidth={1.8} aria-hidden />
    </button>
  );
}
