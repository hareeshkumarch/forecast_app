import { GoTrueClient, isAuthRetryableFetchError, type AuthError } from "@supabase/auth-js";

const PROJECT_URL = process.env.NEXT_PUBLIC_SUPABASE_URL?.trim() ?? "";
const ANON_KEY = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY ?? "";

export const authConfigured = Boolean(PROJECT_URL && ANON_KEY);

let client: GoTrueClient | null = null;

export function supabase(): GoTrueClient | null {
  if (!authConfigured) return null;
  if (!client) {
    const base = new URL(PROJECT_URL.endsWith("/") ? PROJECT_URL : `${PROJECT_URL}/`);
    client = new GoTrueClient({
      url: new URL("auth/v1", base).href,
      headers: { Authorization: `Bearer ${ANON_KEY}`, apikey: ANON_KEY },
      storageKey: `sb-${base.hostname.split(".")[0]}-auth-token`,
      persistSession: true,
      autoRefreshToken: true,
      detectSessionInUrl: true,
    });
  }
  return client;
}

export async function accessToken(): Promise<string | null> {
  const sdk = supabase();
  if (!sdk) return null;
  const { data } = await sdk.getSession();
  return data.session?.access_token ?? null;
}

export async function refreshedAccessToken(): Promise<string | null> {
  const sdk = supabase();
  if (!sdk) return null;
  const { data, error } = await sdk.refreshSession();
  if (error) return null;
  return data.session?.access_token ?? null;
}

const UNREACHABLE = "Could not reach the sign-in service. Check your connection and try again.";

function authFailure(error: AuthError, fallback: string): Error {
  return new Error(isAuthRetryableFetchError(error) ? UNREACHABLE : error.message || fallback);
}

function configuredClient(): GoTrueClient {
  const sdk = supabase();
  if (!sdk) throw new Error("This deployment has no sign-in configured.");
  return sdk;
}

export async function signInWithGoogle(redirectTo?: string): Promise<void> {
  const sdk = configuredClient();

  const { error } = await sdk.signInWithOAuth({
    provider: "google",
    options: {
      redirectTo: redirectTo ?? `${window.location.origin}/dashboard`,
    },
  });
  if (error) throw authFailure(error, "Sign-in could not be started.");
}

export async function signInWithEmail(email: string, password: string): Promise<void> {
  const { error } = await configuredClient().signInWithPassword({ email, password });
  if (error) throw authFailure(error, "That email and password did not sign you in.");
}

export async function signUpWithEmail(
  email: string,
  password: string,
): Promise<{ needsConfirmation: boolean }> {
  const { data, error } = await configuredClient().signUp({
    email,
    password,
    options: { emailRedirectTo: `${window.location.origin}/dashboard` },
  });
  if (error) throw authFailure(error, "The account could not be created.");
  return { needsConfirmation: !data.session };
}

export async function signOut(): Promise<void> {
  await supabase()?.signOut();
}
