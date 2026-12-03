# Pilot implementation

The FastAPI health route, agent service check and React service-status page are running. From the repository root run `uv sync`, then from undercover/ run `npm install` and `npm run dev`. Run `npm run check` there for the full suite.

Phase 1 passed on Python 3.12 and Node 26 with 2 Python tests, 4 frontend tests and one Playwright Chromium workflow. Python and TypeScript line coverage were both 100%. Browser verification used the installed Playwright runner.

Phase 2 provides the 25-claim SQLite queue, full linked evidence, and read-only wording, instructions and handler APIs. Tests verified restart preservation, seed isolation and OpenAPI operation metadata.

Phase 3 implements separate approve, decline, refer, sign-off and simulated payment operations. Passed boundary, competing start, concurrent payment and retry tests. The full suite passed with 8 Python tests, 4 frontend tests and one Chromium workflow.

The phase 4 dispatcher runs inside a single API worker. Start a claim with POST /api/claims/{claim_id}/process or start the waiting queue with POST /api/queue/process. Reposting an unfinished claim resumes its thread. SQLite retains decisions, receipts and events. Quota counters cover requests from this running dispatcher and reset on restart.

The initial provider order in undercover/agent/models.json is provisional. On December 1, 2026, the OpenRouter catalog listed all three configured identifiers as free and tool-capable, and the key metadata endpoint confirmed free-tier access. The dispatcher uses conservative local limits of 10 RPM shared and 5 RPM per model. Configure different verified models and quotas with UNDERCOVER_ROUTING JSON in undercover/.env. Direct NVIDIA candidates use provider "nvidia" and a separately verified provider_rpm entry. Credentials stay in undercover/.env. Metadata verification used no inference requests. See [provider limits](https://openrouter.ai/docs/api/reference/limits).

Phase 5 adds the claim queue, live activity, full evidence, decisions, sign-off and separate payment, instructions and the model leaderboard. Five automated Chromium workflows passed against a temporary SQLite database with delayed stub models, including failure recovery and a $1,000.01 approval.

## Evaluation

The read-only collector accepts claim IDs and configured provider/model identifiers. Run it against an isolated pilot API with the intended inputs. It fetches evidence and the instruction version through the API and writes independent assessments to a new file. Run the collector separately from a live queue sharing the same API key so both workloads respect the account budget.

```sh
uv run -m undercover.agent.collect --api http://127.0.0.1:8000 --claims CLM-1001 CLM-1002 --models openrouter/nvidia/nemotron-3.5-lightning:free openrouter/google/gemma-4-26b-a4b-it:free --output predictions.json
uv run -m undercover.backend.scoring reference-run.json --predictions predictions.json
```

The scorer accepts a reference run with run name, split, instruction_version and cases. Each case identifies a claim_id and a reference with outcome and amount_cents, plus an optional section heading. Optional observations include requires_manual, manual_seconds, assisted_seconds and corrected. Add `--publish-development undercover/claims.sqlite3` only for a completed development comparison intended to set routing preferences. Each candidate must attempt the same cases. Aggregate results are displayed on the leaderboard.

For a fresh second pass, use a combined experiment containing the same metadata, cases and frozen attempts. Run `uv run -m undercover.backend.replay experiment.json --source PROVIDER/MODEL --output replay.json`. Only the original claim IDs go to the collector. Its output records recoveries and newly introduced errors. The four routing comparisons in the scorer estimate queue times from recorded attempts with a common RPM budget and one concurrent call per model. They are offline estimates.

Phase 6 has been exercised with synthetic reference decisions. On the three-case fixture, the higher-ranked stub recovered two payout errors and introduced one error on a previously correct case. Live model accuracy, real queue times, handler correction rates and review-time savings are unmeasured. The held-out assessment requires agreed acceptance thresholds, paired handler observations and explicit evaluation-data access. The pilot database has no published model ranking.

For measured queue times, run `uv run -m undercover.agent.benchmark --claims CLM-1001 CLM-1002 --output benchmark.json` against an isolated API. This runs single-model, distributed, selective-review and parallel policies on the same evidence with a fresh minute window for each policy. Pass `--benchmark benchmark.json` to the scorer to attach observed latency, request volume, rate limits, referrals and joint accuracy for each mode. The synthetic suite exercises all four policies with injected models. To call the pilot agent from another service, use its async `run(claim_id, thread_id)` entry point, which submits to the same dispatcher as the dashboard.

The final full suite passed with 19 Python tests, 10 frontend tests and 5 Chromium workflows. In a six-claim benchmark with 100 ms stubs, a 90-second deadline, 5 RPM per model and 10 RPM shared, one model took 60.104 seconds. Distributing claims across three models took 0.202 seconds. Both modes completed all six claims with six requests. This measures local scheduling under a deliberately binding per-model cap.

## Queue recovery

Only admitted workers mark a claim in progress. A failed assessment returns the claim to waiting for retry with its thread and activity intact. On startup the single dispatcher also recovers interrupted, undecided runs. Process queue retries previously attempted cases first and waits for the active group to finish. When all models become unavailable, the batch waits for a successful scheduled health check and resumes unfinished cases automatically. With healthy alternatives available, the batch retries unfinished cases once before pausing for an explicit retry. This bounds repeated failures while allowing a recovered model to finish the active group. The activity records each assessment's start, model, error category and availability state.

Capacity waits now reconsider all healthy candidates, so a claim cannot remain attached to a failed model while another model has recovered. `request_timeout_seconds` defaults to 90 seconds, bounded by the remaining overall claim deadline (150 seconds in the pilot configuration). Adding candidates no longer divides that timeout: the previous six-model configuration allowed only 25 seconds per assessment. A live recovery run completed CLM-1001 in about 52 seconds and CLM-1003 in about 59 seconds using the NVIDIA Step model. CLM-1001 recorded a simulated payment; CLM-1003 remains behind the handler sign-off gate. This demonstrates execution, not measured decision accuracy. Other attempts still encountered provider throttling and timeouts.

## Model availability

The health registry in agent/health.py probes each configured model with a small completion request before a new queue batch. Each passing model becomes eligible immediately. The pilot configures a 60-second probe timeout. Healthy models are available for initial assessments, fallback and independent review. A failed probe or claim assessment makes the model unhealthy for five minutes. Confirmed credit or daily-quota exhaustion moves it to limit_exceeded for five hours. Longer Retry-After values take precedence. Exhausted credit remains on the five-hour schedule until a probe succeeds.

Troubleshooting note: both 32-token and 128-token probes can end during reasoning, before final text. The probe now accepts nonempty text or a nonempty reasoning response explicitly truncated by the token limit. Empty or malformed responses still fail. Reasoning is neither stored nor exposed. A passing probe establishes endpoint availability; claim responses must still pass schema and business validation. HTTP failures retain their status/code in the health reason. The earlier report that the local API was stopped was incorrect: sandbox networking blocked the localhost connection. Checking outside the sandbox confirmed a running backend and healthy models.

GET /api/model-health returns each model's provider, state, probing flag, checked_at, retry_at and error category. Timestamps are Unix seconds in UTC. New models begin as unknown. SQLite persists retry deadlines, and the background scheduler resumes after restart. Previously healthy models are checked again. One probe per model can run at a time, and probes consume the same configured rate limits as claim requests. The scheduler continues while the backend is running.

The user's added minimaxai/minimax-m3.1-flash, stepfun-ai/step-5-preview and z-ai/glm-5.3-flash identifiers now explicitly use provider nvidia and NVIDIA_API_KEY. NVIDIA's catalog returned all three on December 3, 2026. Configuration sets a conservative local shared budget of 10 RPM for NVIDIA, alongside OpenRouter's existing local 10 RPM budget. These values describe the pilot's settings. Actual account limits and model availability can be lower.

Configure probe_timeout_seconds, unhealthy_retry_seconds and limit_retry_seconds in agent/models.json or the full UNDERCOVER_ROUTING override. A generic 429 uses the unhealthy interval. Explicit insufficient-credit, budget or daily-quota errors use the limit-exceeded interval. Shared account limits apply across that provider's models. An explicitly identified upstream model failure affects that model. OpenRouter also documents a transient in-flight budget error, which uses the unhealthy interval. [OpenRouter error reference](https://github.com/OpenRouterTeam/docs/blob/main/api_reference/errors-and-debugging.mdx)

The full suite passed with 48 Python tests, 10 frontend tests and 5 Chromium workflows. Python coverage was 88.71%. Regression checks cover switching models during capacity waits, request deadlines independent of candidate count, bounded batch recovery, and truncated reasoning probes. Health tests use fake clocks, mock HTTP responses and injected probe functions. Provider metadata verification used the NVIDIA catalog. Live claim accuracy and aggregate model probe success rates remain unmeasured.

A further improvement to evaluate is a daily probe budget and increasing intervals after repeated failures. Five-minute probes can consume a meaningful share of a free account's request allowance. Measure probe requests, recovery delay and successful claim throughput before choosing that policy.
