import * as Tooltip from "@radix-ui/react-tooltip";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const hooks = vi.hoisted(() => ({ me: undefined as Record<string, unknown> | undefined }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/components/dashboard/workspace-switcher", () => ({ WorkspaceSwitcher: () => null }));
vi.mock("@/hooks/use-dashboard", () => ({ useCurrentUser: () => ({ data: hooks.me }) }));
vi.mock("@/lib/supabase", () => ({ authConfigured: false, supabase: () => null, signOut: vi.fn() }));

const GRAFANA = "https://forecast.grafana.net/d/forecast-hub-ops/forecast-hub-operations";
const ADMIN = { authenticated: true, status: "approved", role: "admin", is_admin: true };
const MEMBER = { authenticated: true, status: "approved", role: "member", is_admin: false };

async function sidebar(url: string | undefined, me: Record<string, unknown>) {
  vi.resetModules();
  vi.stubEnv("NEXT_PUBLIC_GRAFANA_URL", url ?? "");
  hooks.me = me;
  const { AppSidebarBody } = await import("@/components/dashboard/app-sidebar");
  render(
    <Tooltip.Provider>
      <AppSidebarBody />
    </Tooltip.Provider>,
  );
  return screen.queryByRole("link", { name: "Monitoring (opens in a new tab)" });
}

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("the Monitoring link", () => {
  it("takes an administrator to Grafana in a new tab", async () => {
    const link = await sidebar(GRAFANA, ADMIN);

    expect(link).toHaveAttribute("href", GRAFANA);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("is not offered to anyone who is not an administrator", async () => {
    expect(await sidebar(GRAFANA, MEMBER)).toBeNull();
    expect(screen.getByRole("link", { name: "Account" })).toBeInTheDocument();
  });

  it("is offered when sign-in is switched off, as every other admin view is", async () => {
    expect(await sidebar(GRAFANA, { authenticated: false })).not.toBeNull();
  });

  it("stays hidden until a Grafana address is configured", async () => {
    expect(await sidebar(undefined, ADMIN)).toBeNull();
  });

  it("ignores an address that is not a web link", async () => {
    expect(await sidebar("javascript:alert(1)", ADMIN)).toBeNull();
  });
});
