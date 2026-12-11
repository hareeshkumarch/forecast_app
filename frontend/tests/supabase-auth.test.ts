import { AuthApiError, AuthRetryableFetchError } from "@supabase/auth-js";
import type * as AuthJs from "@supabase/auth-js";
import { afterEach, describe, expect, it, vi } from "vitest";

const signInWithPassword = vi.hoisted(() => vi.fn());
const constructed = vi.hoisted(() => [] as unknown[]);

vi.mock("@supabase/auth-js", async (original) => ({
  ...(await original<typeof AuthJs>()),
  GoTrueClient: class {
    signInWithPassword = signInWithPassword;
    constructor(options: unknown) {
      constructed.push(options);
    }
  },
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
  constructed.length = 0;
});

describe("the auth client", () => {
  it("keeps the session under the key supabase-js used, so signed-in people stay signed in", async () => {
    const { supabase } = await load();

    supabase();

    expect(constructed).toEqual([
      expect.objectContaining({
        url: "https://example.supabase.co/auth/v1",
        storageKey: "sb-example-auth-token",
        headers: { Authorization: "Bearer anon", apikey: "anon" },
      }),
    ]);
  });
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
