import { AuthApiError, AuthRetryableFetchError } from "@supabase/supabase-js";
import type * as SupabaseJs from "@supabase/supabase-js";
import { afterEach, describe, expect, it, vi } from "vitest";

const signInWithPassword = vi.hoisted(() => vi.fn());

vi.mock("@supabase/supabase-js", async (original) => ({
  ...(await original<typeof SupabaseJs>()),
  createClient: () => ({ auth: { signInWithPassword } }),
}));

async function load() {
  vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co");
  vi.stubEnv("NEXT_PUBLIC_SUPABASE_ANON_KEY", "anon");
  vi.resetModules();
  return import("@/lib/supabase");
}

afterEach(() => {
  vi.unstubAllEnvs();
  signInWithPassword.mockReset();
});

describe("email sign-in errors", () => {
  it("explains an unreachable sign-in service instead of the raw fetch error", async () => {
    signInWithPassword.mockResolvedValue({ error: new AuthRetryableFetchError("Failed to fetch", 0) });
    const { signInWithEmail } = await load();

    await expect(signInWithEmail("a@b.co", "pw")).rejects.toThrow(
      "Could not reach the sign-in service. Check your connection and try again.",
    );
  });

  it("passes the service's own reason through", async () => {
    signInWithPassword.mockResolvedValue({
      error: new AuthApiError("Invalid login credentials", 400, "invalid_credentials"),
    });
    const { signInWithEmail } = await load();

    await expect(signInWithEmail("a@b.co", "pw")).rejects.toThrow("Invalid login credentials");
  });
});
