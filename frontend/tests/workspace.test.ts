import { afterEach, describe, expect, it, vi } from "vitest";

import { forecastEventsUrl, getWorkspaces } from "@/lib/api";
import { chooseWorkspace, chosenWorkspace, WORKSPACE_HEADER } from "@/lib/workspace";

function mockFetch(body: unknown) {
  const spy = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    headers: new Headers(),
    json: async () => body,
  } as Response);
  vi.stubGlobal("fetch", spy);
  return spy;
}

function sentHeaders(spy: ReturnType<typeof mockFetch>): Headers {
  const init = spy.mock.calls[0]?.[1] as RequestInit | undefined;
  return new Headers(init?.headers);
}

afterEach(() => {
  chooseWorkspace(null);
  vi.unstubAllGlobals();
});

describe("the chosen workspace", () => {
  it("is remembered until it is cleared", () => {
    expect(chosenWorkspace()).toBeNull();
    chooseWorkspace("ws-2");
    expect(chosenWorkspace()).toBe("ws-2");
    chooseWorkspace(null);
    expect(chosenWorkspace()).toBeNull();
  });

  it("rides on every request once chosen", async () => {
    chooseWorkspace("ws-2");
    const spy = mockFetch([]);

    await getWorkspaces();

    expect(sentHeaders(spy).get(WORKSPACE_HEADER)).toBe("ws-2");
  });

  it("is left off when none was chosen, so the server picks the default", async () => {
    const spy = mockFetch([]);

    await getWorkspaces();

    expect(sentHeaders(spy).has(WORKSPACE_HEADER)).toBe(false);
  });

  it("reaches the progress stream, which cannot send headers", () => {
    chooseWorkspace("ws-2");

    const url = new URL(forecastEventsUrl("run-1", "abc.def.ghi"));

    expect(url.searchParams.get("workspace_id")).toBe("ws-2");
    expect(url.searchParams.get("access_token")).toBe("abc.def.ghi");
  });
});
