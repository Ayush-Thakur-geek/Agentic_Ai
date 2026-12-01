import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it.each([
  [200, "Service available"],
  [503, "Service unavailable"],
] as const)("reports HTTP %d", async (status, message) => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ status: "ok" }, { status })),
  );
  render(<App />);
  expect(await screen.findByText(message)).toBeTruthy();
});
it("reports a lost connection", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  render(<App />);
  expect(await screen.findByText("Service unavailable")).toBeTruthy();
});
