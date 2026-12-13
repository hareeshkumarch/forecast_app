"use client";

import { useEffect } from "react";

import { PREFS_STORAGE_KEY, usePrefsStore } from "@/stores/prefs-store";

export function usePreferencesSync(): void {
  const hydrate = usePrefsStore((state) => state.hydrate);
  const syncSystemTheme = usePrefsStore((state) => state.syncSystemTheme);

  useEffect(() => {
    hydrate();

    const query = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => syncSystemTheme();
    const onStorage = (event: StorageEvent) => {
      if (event.key === PREFS_STORAGE_KEY) hydrate(true);
    };
    query.addEventListener("change", onChange);
    window.addEventListener("storage", onStorage);
    return () => {
      query.removeEventListener("change", onChange);
      window.removeEventListener("storage", onStorage);
    };
  }, [hydrate, syncSystemTheme]);
}
