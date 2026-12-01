import { useEffect, useState } from "react";

type QueueItem = {
  claim_id: string;
  summary: string;
  attempted?: boolean;
  status: string;
};
type Decision = {
  outcome: string;
  reason: string;
  section: string;
  amount_cents?: number;
  calculation?: string;
};
type Claim = QueueItem & {
  decision: Decision | null;
  thread_id: string | null;
  receipt: { receipt_id: string; amount_cents: number } | null;
  signature: { handler_id: string } | null;
  [key: string]: unknown;
};
type Activity = {
  id: number;
  timestamp: string;
  kind: string;
  details: {
    message?: string;
    model?: string;
    error?: string;
    outcome?: string;
    route?: string;
    valid?: boolean;
  };
};
type Score = {
  model: string;
  correct: number;
  attempted: number;
  accuracy: number;
  latency: number;
  failure_rate: number;
};
type Page = "queue" | "instructions" | "leaderboard";
const labels: Record<string, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  waiting_for_sign_off: "Waiting for sign-off",
  decided: "Decided",
};
const money = (n: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(
    n / 100,
  );
async function request<T>(
  path: string,
  method = "GET",
  body?: object,
): Promise<T> {
  const response = await fetch("/api/" + path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const error = await response.json();
    throw new Error(
      typeof error.detail === "string" ? error.detail : "Request failed",
    );
  }
  return response.json();
}
function Evidence({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <>None</>;
  if (Array.isArray(value))
    return value.length ? (
      <ul>
        {value.map((v, i) => (
          <li key={i}>
            <Evidence value={v} />
          </li>
        ))}
      </ul>
    ) : (
      <>None</>
    );
  if (typeof value === "object")
    return (
      <dl>
        {Object.entries(value).map(([k, v]) => (
          <div key={k}>
            <dt>{k.replaceAll("_", " ")}</dt>
            <dd>
              <Evidence value={v} />
            </dd>
          </div>
        ))}
      </dl>
    );
  return <>{String(value)}</>;
}
function currentClaim() {
  return decodeURIComponent(window.location.hash.slice(1));
}
export function Desk() {
  const [page, setPage] = useState<Page>("queue"),
    [id, setId] = useState(currentClaim);
  const [queue, setQueue] = useState<QueueItem[]>([]),
    [claim, setClaim] = useState<Claim | null>(null),
    [events, setEvents] = useState<Activity[]>([]);
  const [text, setText] = useState(""),
    [scores, setScores] = useState<Score[]>([]),
    [run, setRun] = useState("");
  const [handlers, setHandlers] = useState<
      { handler_id: string; name: string }[]
    >([]),
    [handler, setHandler] = useState("");
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [revision, refresh] = useState(0);
  useEffect(() => {
    const update = () => {
      setId(currentClaim());
      setPage("queue");
      setClaim(null);
      setHandler("");
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        if (page === "queue") {
          const [rows, staff, detail, trace] = await Promise.all([
            request<QueueItem[]>("claims"),
            request<typeof handlers>("handlers"),
            id ? request<Claim>("claims/" + id) : null,
            id ? request<Activity[]>("claims/" + id + "/events") : [],
          ]);
          if (active) {
            setQueue(rows);
            setHandlers(staff);
            setClaim(detail);
            setEvents(trace);
          }
        } else if (page === "instructions") {
          const instructions = await request<{ text: string }>("instructions");
          if (active) setText(instructions.text);
        } else {
          const board = await request<{ models: Score[]; run: string }>(
            "model-leaderboard",
          );
          if (active) {
            setScores(board.models);
            setRun(board.run);
          }
        }
      } catch (e) {
        if (active) setError(String(e));
      } finally {
        if (active && page === "queue") timer = setTimeout(load, 800);
      }
    }
    void load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [id, page, revision]);
  async function act(path: string, body?: object) {
    setBusy(true);
    setError("");
    try {
      await request(path, "POST", body);
      refresh((r) => r + 1);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  function navigate(p: Page) {
    setPage(p);
    setError("");
    if (p === "queue" && id) window.location.hash = "";
  }
  const base = "claims/" + id + "/";
  return (
    <section className="desk">
      <nav aria-label="Claims desk">
        {(["queue", "instructions", "leaderboard"] as const).map((p) => (
          <button
            key={p}
            aria-current={p === page ? "page" : undefined}
            onClick={() => navigate(p)}
          >
            {p === "queue"
              ? "Claim queue"
              : p === "instructions"
                ? "Instructions"
                : "Model leaderboard"}
          </button>
        ))}
      </nav>
      {error && <p role="alert">{error}</p>}
      {page === "instructions" && (
        <article>
          <h2>Agent instructions</h2>
          <p>{text}</p>
        </article>
      )}
      {page === "leaderboard" && (
        <article>
          <h2>Model leaderboard</h2>
          {scores.length ? (
            <>
              <p>Evaluation {run}</p>
              <table>
                <thead>
                  <tr>
                    {[
                      "Model",
                      "Correct / attempted",
                      "Accuracy",
                      "Latency (s)",
                      "Failure rate",
                    ].map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {scores.map((s) => (
                    <tr key={s.model}>
                      <td>{s.model}</td>
                      <td>
                        {s.correct} / {s.attempted}
                      </td>
                      <td>{(100 * s.accuracy).toFixed(1)}%</td>
                      <td>{s.latency.toFixed(2)}</td>
                      <td>{(100 * s.failure_rate).toFixed(1)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : (
            <p>No scored evaluation yet.</p>
          )}
        </article>
      )}
      {page === "queue" && !id && (
        <article>
          <header>
            <h2>
              Claim queue <small>{queue.length}</small>
            </h2>
            <button
              className="primary"
              disabled={busy || !queue.some((c) => c.status === "waiting")}
              onClick={() => void act("queue/process")}
            >
              Process queue
            </button>
          </header>
          {queue.some((c) => c.status === "waiting" && c.attempted) && (
            <p>
              Unfinished claims will be retried first when you process the
              queue.
            </p>
          )}
          <div className="queue">
            {queue.map((c) => (
              <a key={c.claim_id} href={"#" + encodeURIComponent(c.claim_id)}>
                <code>{c.claim_id}</code>
                <strong>{c.summary}</strong>
                <span className={"badge " + c.status}>
                  {c.status === "waiting" && c.attempted
                    ? "Waiting for retry"
                    : labels[c.status]}
                </span>
              </a>
            ))}
          </div>
        </article>
      )}
      {page === "queue" && claim && (
        <article>
          <a href="#">Back to queue</a>
          <header>
            <h2>{claim.summary}</h2>
            <span className={"badge " + claim.status}>
              {labels[claim.status]}
            </span>
          </header>
          <code>{id}</code>
          <p>{String(claim.story)}</p>
          {claim.status === "waiting" && (
            <button
              className="primary"
              disabled={busy}
              onClick={() => void act(base + "process")}
            >
              {claim.thread_id && events.length
                ? "Resume claim"
                : "Process claim"}
            </button>
          )}
          {claim.decision && (
            <section>
              <h3>Decision</h3>
              <strong>{claim.decision.outcome}</strong>
              <p>{claim.decision.reason}</p>
              <p>{claim.decision.section}</p>
              {claim.decision.amount_cents !== undefined && (
                <>
                  <h3>Approved payout</h3>
                  <strong>{money(claim.decision.amount_cents)}</strong>
                  <p>{claim.decision.calculation}</p>
                  <p>
                    {claim.receipt ? "Simulated payment recorded" : "Unpaid"}
                  </p>
                </>
              )}
            </section>
          )}
          {claim.status === "waiting_for_sign_off" && (
            <section>
              <label>
                Handler{" "}
                <select
                  value={handler}
                  onChange={(e) => setHandler(e.target.value)}
                >
                  <option value="">Select handler</option>
                  {handlers.map((h) => (
                    <option key={h.handler_id} value={h.handler_id}>
                      {h.name}
                    </option>
                  ))}
                </select>
              </label>
              <button
                disabled={busy || !handler}
                onClick={() =>
                  void act(base + "sign-off", { handler_id: handler })
                }
              >
                Sign off payout
              </button>
            </section>
          )}
          {claim.signature && (
            <p>
              Signed by{" "}
              {handlers.find(
                (h) => h.handler_id === claim.signature?.handler_id,
              )?.name ?? claim.signature.handler_id}
            </p>
          )}
          {claim.decision?.outcome === "approve" &&
            claim.status === "in_progress" &&
            !claim.receipt && (
              <button
                disabled={busy}
                onClick={() =>
                  void act(base + "payment", {
                    amount_cents: claim.decision?.amount_cents,
                  })
                }
              >
                Record simulated payment
              </button>
            )}
          {claim.receipt && (
            <p>
              Receipt <code>{claim.receipt.receipt_id}</code>
            </p>
          )}
          <h3>Activity</h3>
          {claim.thread_id && <code>{claim.thread_id}</code>}
          <ol>
            {events.map((e) => (
              <li key={e.id}>
                <time>{e.timestamp}</time> <strong>{e.kind}</strong>{" "}
                {e.details.message ??
                  e.details.error ??
                  e.details.outcome ??
                  [e.details.model, e.details.route]
                    .filter(Boolean)
                    .join(" · ")}
              </li>
            ))}
          </ol>
          <h3>Claim evidence</h3>
          {Object.entries(claim)
            .filter(
              ([k]) =>
                ![
                  "decision",
                  "status",
                  "receipt",
                  "signature",
                  "thread_id",
                  "claim_id",
                  "summary",
                  "story",
                ].includes(k),
            )
            .map(([k, v]) => (
              <details key={k}>
                <summary>{k.replaceAll("_", " ")}</summary>
                <Evidence value={v} />
              </details>
            ))}
        </article>
      )}
    </section>
  );
}
