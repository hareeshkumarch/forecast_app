import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ErrorBoundary } from "@/components/ui/error-boundary";

function Broken(): never {
  throw new Error("boom");
}

function Host() {
  const [open, setOpen] = useState(true);
  return (
    <ErrorBoundary label="dialog" resetKey={open} onDismiss={() => setOpen(false)}>
      {open ? <Broken /> : <p>Dialog closed</p>}
    </ErrorBoundary>
  );
}

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("the error boundary", () => {
  it("offers no close action for an inline panel", () => {
    render(
      <ErrorBoundary label="panel">
        <Broken />
      </ErrorBoundary>,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("The panel stopped rendering");
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
  });

  it("lets a broken dialog be closed without reloading", () => {
    render(<Host />);

    expect(screen.getByRole("alert")).toHaveTextContent("The dialog stopped rendering");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));

    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("Dialog closed")).toBeInTheDocument();
  });
});
