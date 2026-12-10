import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const auth = vi.hoisted(() => ({
  signInWithEmail: vi.fn(),
  signInWithGoogle: vi.fn(),
  signUpWithEmail: vi.fn(),
  signOut: vi.fn(),
}));

vi.mock("@/lib/supabase", () => auth);

import { SignInPrompt } from "@/components/auth/sign-in-gate";

function fill(email: string, password: string) {
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: email } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: password } });
}

beforeEach(() => {
  Object.values(auth).forEach((mock) => mock.mockReset());
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
});

describe("the sign-in card", () => {
  it("opens on sign in and signs in with an email and password", async () => {
    auth.signInWithEmail.mockResolvedValue(undefined);
    render(<SignInPrompt />);

    expect(screen.getByRole("button", { name: "Sign in", pressed: true })).toBeTruthy();
    fill(" planner@example.com ", "hunter22");
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));

    await waitFor(() =>
      expect(auth.signInWithEmail).toHaveBeenCalledWith("planner@example.com", "hunter22"),
    );
    expect(auth.signUpWithEmail).not.toHaveBeenCalled();
  });

  it("opens on sign up when the link asked for it, and asks for confirmation", async () => {
    window.history.replaceState(null, "", "/signin?mode=signup");
    auth.signUpWithEmail.mockResolvedValue({ needsConfirmation: true });
    render(<SignInPrompt />);

    expect(screen.getByRole("button", { name: "Sign up", pressed: true })).toBeTruthy();
    fill("new@example.com", "secret1");
    fireEvent.click(screen.getByRole("button", { name: "Sign Up" }));

    expect(await screen.findByText("Check your inbox")).toBeTruthy();
    expect(screen.getByText("new@example.com")).toBeTruthy();
  });

  it("shows why a sign-in was refused and lets the person try again", async () => {
    auth.signInWithEmail.mockRejectedValue(new Error("Invalid login credentials"));
    render(<SignInPrompt />);

    fill("planner@example.com", "wrong");
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));

    expect((await screen.findByRole("alert")).textContent).toBe("Invalid login credentials");
    expect(
      (screen.getByRole("button", { name: "Sign In" }) as HTMLButtonElement).disabled,
    ).toBe(false);
  });

  it("switching tabs clears the last error", async () => {
    auth.signInWithEmail.mockRejectedValue(new Error("Invalid login credentials"));
    render(<SignInPrompt />);

    fill("planner@example.com", "wrong");
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
    await screen.findByRole("alert");

    fireEvent.click(screen.getByRole("button", { name: "Sign up" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
