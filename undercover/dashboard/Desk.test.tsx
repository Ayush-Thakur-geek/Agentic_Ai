import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Desk } from "./Desk";
const summary = "Flight delayed";
const c = {
  claim_id: "TEST",
  summary,
  status: "waiting",
  thread_id: null,
  decision: null,
  receipt: null,
  signature: null,
  story: "Flight canceled",
  items: [{ amount: 25 }],
  empty: [],
  missing: null,
};
const board = {
  run: "trial",
  models: [
    {
      model: "a",
      attempted: 2,
      correct: 1,
      accuracy: 0.5,
      latency: 1,
      failure_rate: 0.5,
    },
  ],
};
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});
function mount(record: Record<string, unknown> = { ...c }, scored = true) {
  const fetcher = vi.fn(async (path: string, init: RequestInit) => {
    if (init.method === "POST") return Response.json({ recorded: true });
    const data: Record<string, unknown> = {
      "/api/claims": [record],
      "/api/claims/TEST": record,
      "/api/handlers": [{ name: "Dana", handler_id: "h" }],
      "/api/claims/TEST/events": [
        {
          id: 1,
          kind: "assessment",
          details: { model: "a", route: "initial" },
        },
      ],
      "/api/instructions": { text: "Cite a section" },
      "/api/model-leaderboard": scored ? board : { run: null, models: [] },
    };
    return Response.json(data[path]);
  });
  vi.stubGlobal("fetch", fetcher);
  render(<Desk />);
  return fetcher;
}
it("opens the queue, evidence, instructions and rankings", async () => {
  const fetcher = mount();
  const link = await screen.findByRole("link", { name: /Flight delayed/ });
  fireEvent.click(screen.getByText("Process queue"));
  await waitFor(() =>
    expect(fetcher).toHaveBeenCalledWith(
      "/api/queue/process",
      expect.objectContaining({ method: "POST" }),
    ),
  );
  fireEvent.click(link);
  await screen.findByText("Flight canceled");
  fireEvent.click(screen.getByText("Process claim"));
  await screen.findByText("items");
  fireEvent.click(screen.getByText("Instructions"));
  await screen.findByText("Cite a section");
  fireEvent.click(screen.getByText("Model leaderboard"));
  await screen.findByText("1 / 2");
  fireEvent.click(screen.getByText("Claim queue"));
  await screen.findByRole("link", { name: /Flight delayed/ });
});
it("shows an empty evaluation", async () => {
  mount({ ...c }, false);
  fireEvent.click(screen.getByText("Model leaderboard"));
  await screen.findByText("No scored evaluation yet.");
});
it.each(["waiting_for_sign_off", "in_progress", "decided"])(
  "handles payment state %s",
  async (status) => {
    window.history.replaceState(null, "", "/#TEST");
    const record = {
      ...c,
      status,
      thread_id: "thread",
      decision: {
        outcome: "approve",
        amount_cents: 100001,
        reason: "Covered",
        section: "Section 3",
        calculation: "Item limits applied",
      },
      signature: status === "waiting_for_sign_off" ? null : { handler_id: "h" },
      receipt: status === "decided" ? { receipt_id: "receipt" } : null,
    };
    const fn = mount(record);
    await screen.findByText("$1,000.01");
    if (status === "waiting_for_sign_off") {
      fireEvent.change(screen.getByRole("combobox"), {
        target: { value: "h" },
      });
      fireEvent.click(screen.getByText("Sign off payout"));
      await waitFor(() =>
        expect(fn).toHaveBeenCalledWith(
          "/api/claims/TEST/sign-off",
          expect.objectContaining({ method: "POST" }),
        ),
      );
    } else if (status === "in_progress") {
      fireEvent.click(screen.getByText("Record simulated payment"));
      await screen.findByText("Signed by Dana");
    } else {
      await screen.findByText("Simulated payment recorded");
    }
  },
);
it("shows API failures", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(
        Response.json({ detail: "Unavailable" }, { status: 503 }),
      ),
  );
  render(<Desk />);
  await screen.findByRole("alert");
});
