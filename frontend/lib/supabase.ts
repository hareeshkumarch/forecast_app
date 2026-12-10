import {
  createClient,
  isAuthRetryableFetchError,
  type AuthError,
  type SupabaseClient,
} from "@supabase/supabase-js";

const URL = process.env.NEXT_PUBLIC_SUPABASE_URL ?? "";
const ANON_KEY = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY ?? "";

export const authConfigured = Boolean(URL && ANON_KEY);

let client: SupabaseClient | null = null;

export function supabase(): SupabaseClient | null {
  if (!authConfigured) return null;
  client ??= createClient(URL, ANON_KEY, {
    auth: {
      persistSession: true,
      autoRefreshToken: true,
      detectSessionInUrl: true,
    },
  });
  return client;
}

export async function accessToken(): Promise<string | null> {
  const sdk = supabase();
  if (!sdk) return null;
  const { data } = await sdk.auth.getSession();
  return data.session?.access_token ?? null;
}

export async function refreshedAccessToken(): Promise<string | null> {
  const sdk = supabase();
  if (!sdk) return null;
  const { data, error } = await sdk.auth.refreshSession();
  if (error) return null;
  return data.session?.access_token ?? null;
}

const UNREACHABLE = "Could not reach the sign-in service. Check your connection and try again.";

function authFailure(error: AuthError, fallback: string): Error {
  return new Error(isAuthRetryableFetchError(error) ? UNREACHABLE : error.message || fallback);
}

function configuredClient(): SupabaseClient {
  const sdk = supabase();
  if (!sdk) throw new Error("This deployment has no sign-in configured.");
  return sdk;
}

export async function signInWithGoogle(redirectTo?: string): Promise<void> {
  const sdk = configuredClient();

  const { error } = await sdk.auth.signInWithOAuth({
    provider: "google",
    options: {
      redirectTo: redirectTo ?? `${window.location.origin}/dashboard`,
    },
  });
  if (error) throw authFailure(error, "Sign-in could not be started.");
}

export async function signInWithEmail(email: string, password: string): Promise<void> {
  const { error } = await configuredClient().auth.signInWithPassword({ email, password });
  if (error) throw authFailure(error, "That email and password did not sign you in.");
}

export async function signUpWithEmail(
  email: string,
  password: string,
): Promise<{ needsConfirmation: boolean }> {
  const { data, error } = await configuredClient().auth.signUp({
    email,
    password,
    options: { emailRedirectTo: `${window.location.origin}/dashboard` },
  });
  if (error) throw authFailure(error, "The account could not be created.");
  return { needsConfirmation: !data.session };
}

export async function signOut(): Promise<void> {
  await supabase()?.auth.signOut();
}
