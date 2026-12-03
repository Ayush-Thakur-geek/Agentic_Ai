# UnderCover claims pilot

The three handlers need to see which claims the agent settled, which need judgment, and which approved payouts need sign-off. Test the pilot against their existing decisions and measure the time they spend reviewing its work. Keep payments simulated. Customer messages, sign-in and the claims manual are outside the pilot.

The phases below are cumulative. API examples specify proposed contracts. Use isolated SQLite databases and stub models for automated checks. Run uv commands from the repository root and npm commands from undercover/. After each phase, verify its criteria, update STATUS.md, check off verified items here and commit through the pre-commit hook.

## 1. Establish a runnable baseline

STATUS.md describes a health endpoint, agent entry point, dashboard and browser test, but their directories are empty in this checkout. Check tracked sources before recreating missing pieces. Preserve existing package scripts and align their working directories with PROCESS.md.

- [x] With Python 3.12 and Node 26, run `uv sync`, then `npm install` and `npm run dev`. Both services start. The install configures a hook sourced in undercover/ that runs the package's formatting, lint, type and unit checks from the Git root.
- [x] `GET /api/health` returns 200 and `{"status":"ok"}`. In Playwright MCP, open the Vite URL and verify the page reports the backend is available.
- [x] `npm run check` passes Ruff, Pyright, pytest, Prettier, ESLint, strict TypeScript, Vitest and Playwright. Enforce at least 80% coverage for both Python and TypeScript.

## 2. Give handlers and the agent the same claim record

Seed SQLite from an explicit list of company settings, plans, policies, customers, handlers, queue claims and policy wording. Store versioned handling instructions accessible through a read-only operation. Scope each claim read to its linked customer and trip. The wording is short enough to return in full.

- [x] Start twice against the same database. `GET /api/claims` returns the same 25 distinct queue claims, initially waiting, and a restart preserves existing work.
- [x] `GET /api/claims/CLM-1001` returns 200 with the story, line items, document text, POL-2001, plan terms, add-ons and CUS-3001's history. An unknown ID returns 404. Wording and instructions endpoints return the seeded text.
- [x] `npm run check:python` verifies seed isolation using synthetic excluded files, required request fields, unique explicit operation IDs and one-line API docstrings. The importer never traverses evals/ or security/ or loads the manual.

## 3. Enforce decisions and payment rules in the backend

Persist outcome separately from queue status. Starting work moves waiting to in progress. Declines and referrals finish the agent's work as decided, with the referral reason visible. An approval records the amount and calculation. Above the company limit it moves to waiting for sign-off. Payment is a separate transactional operation, with one simulated ledger entry per claim and amounts compared in integer cents.

- [x] On a started fixture, POST to its /approve operation, payout, calculation, two or three sentences of reasons and a wording section. For $1,000.01 the response shows approve and waiting for sign-off, and the ledger is empty. Use separate operation schemas for outcomes with different required fields.
- [x] `POST /api/claims/{id}/payment` with `{"amount_cents":100001}` returns 409 before sign-off, including when called directly. Handler-only `POST /api/claims/{id}/sign-off` with the handler ID records who signed for that amount. The same payment now succeeds and the claim is decided. Exclude sign-off from all agent tools.
- [x] `npm run check:python` exercises $999.99, $1,000.00 and $1,000.01, mismatched amounts, declined and referred claims, competing starts, concurrent payments and retry after a lost response. The two lower amounts can be paid directly after approval. Repeated identical payments return the existing receipt. Conflicts leave the ledger and decision intact.

## 4. Distribute claims across models within provider quotas

Implement LangChain create_agent behind run(claim_id, thread_id). Fetch instructions and claim evidence via the API. Use the model to interpret evidence against policy sections. Use code for currency arithmetic and validation. Treat stories and document text as evidence. Record timestamped events for reads, proposed outcome, committed actions and failures so handlers can follow a run. Keep credentials and private model reasoning out of events.

Use a bounded worker pool to process different claims at the same time. Each worker acquires a waiting claim atomically through the API. Route routine claims to a fast eligible model with capacity. Start with configurable preferences and use the measured rankings from phase 6 when available. Run two independent assessments in parallel when conflicting evidence or competing policy clauses could change the outcome. If a routine proposal fails validation, request a second assessment from a higher-ranked eligible model. When required evidence is missing, refer the claim and identify what the handler needs.

- [x] Starting a queued claim through the API returns 202 with a thread ID. With a delayed stub, the events endpoint exposes a read before the decision is ready. A completed trace links the decision, wording section and any payment receipt. A failed run shows the last completed step and can resume safely.
- [x] With six queued fixtures and three eligible stub models, verify three distinct routine claims can run simultaneously and each gets one assessment. As capacity frees up, the next waiting claim starts. Competing workers and retries produce a single committed decision per claim.
- [x] Before enabling a model, verify free access and the applicable rate limits for the configured account. Reserve capacity atomically before every model request, including tool follow-ups, retries and second opinions. Enforce both shared account or provider limits and applicable model limits, with a separate in-flight cap. In a fake-clock test, two models sharing a quota stay within the configured window together. A 429 pauses the affected quota until the provider's retry time or configured backoff expires. Pending work resumes as capacity returns.
- [x] With stub models, verify a difficult claim gets two independent proposals from the same evidence. Persist the model, route reason, proposal, validation outcome and timing for each attempt. If a required second assessment is unavailable by the deadline, send the claim for handler review before payment. Sample a configurable share of routine decisions for read-only second assessments to detect errors that pass validation.
- [x] Default to configured OpenRouter fallback. Configure direct NVIDIA separately. Before enabling a live candidate verify its identifier, availability, pricing and tool support with its provider. `npm run check:python` uses stubs for timeout, rate limit, outage and malformed output, verifying ordered fallback within one deadline.
- [x] In bounded concurrent mode candidates can read and propose. Only the coordinator can write. Reject invalid proposals, rank valid ones by measured performance then latency, and refer consequential disagreement for review. If all fail, record the failure without changing the claim for that step. Tests verify these paths and one payment at most.
- [x] Inspect captured stub inputs and tool calls. All business data comes through the API. Instructions embedded in a synthetic claim cannot grant sign-off or bypass payment validation.

### Model health checks

Before a new queue batch, probe the configured models with a small completion request. Admit each successful model as its response arrives. Keep separate healthy, unhealthy and limit-exceeded states, with an initial unknown state while a model awaits its first check. Route all claim assessments, fallbacks and independent reviews through healthy candidates. A failed claim call removes the model from eligibility immediately.

Retry unhealthy models after five minutes and models with confirmed exhausted credit or daily quota after five hours. Honor a longer provider Retry-After value. Persist cooldown deadlines in SQLite and revalidate previously healthy models after a restart. Probes share the same provider and model request budgets as claim calls. Treat shared account exhaustion across all models on that account, and isolate an explicitly upstream failure to the affected model.

- [x] With delayed stub probes, a healthy model begins work before a slower probe finishes. Failed probes and timed-out assessments enter the unhealthy group. Repeated submissions reuse the pending probe.
- [x] Fake-clock checks verify a five-minute unhealthy cooldown and a five-hour exhausted-limit cooldown. A successful recheck restores eligibility. Failed credit rechecks retain the five-hour interval, and a late success from an older probe cannot override a newer account failure.
- [x] Through POST /api/queue/process, claims stay waiting when all models are unavailable. After recovery, the batch resumes unfinished claims on their original threads before starting later claims.
- [x] GET /api/model-health returns 200 with each provider, model, state, probing flag, last check time, retry time and error category. Retry deadlines survive backend restart. Browser workflows continue to pass using injected probes and assessment models.
- [x] The three added NVIDIA identifiers use the NVIDIA endpoint and credential, with a separate configured request budget. NVIDIA's model catalog recognized all three identifiers on December 3, 2026.
- [x] npm run check passes with the health scheduler and queue recovery regressions. Network-free tests cover timeout, malformed response, temporary throttling, exhausted credit, persistence, request-budget sharing and recovery.

The configured probe timeout is 60 seconds. A probe accepts final text or a reasoning response explicitly truncated by the token limit, without storing that reasoning. Request caps are configurable local budgets, with 10 RPM shared per provider. A proposed follow-up experiment is to measure daily probe consumption and recovery time before introducing a daily probe budget or increasing retry intervals after repeated failures.

- [x] Capacity waits reconsider recovered models; adding six models does not shorten an individual assessment's request timeout. A failed batch with healthy candidates retries its unfinished cases once, preserving their threads, and then pauses on repeated failure. Tests verify recovery and bound repeated failures.

## 5. Put the workflow in the handler's hands

Build the queue, claim detail, live steps and read-only instructions in React. Use plain status labels, the brand palette and typography, and US dollar formatting. Poll the backend during active work. Move to streaming only if observed delays keep handlers from seeing meaningful progress.

- [x] In Playwright MCP, open the queue, open a waiting claim, inspect its evidence and start it. With a delayed stub, observe in progress and successive steps without reloading. Refresh and confirm the same thread, decision, payout calculation, cited section and explanation remain accessible.
- [x] Walk a $1,000.01 approval through waiting for sign-off. Verify the unpaid amount before selecting a handler and signing, then observe the separate simulated payment and final receipt. Reopen the claim and verify sign-off attribution. Walk a referral and a decline and verify their reasons.
- [x] In Playwright MCP, read the instructions, navigate by keyboard and check status labels and money in both color modes. `npm run check:ts` and `npm run e2e` pass with stubbed runs, including a failed run and recovery.
- [x] With scored fixtures, `GET /api/model-leaderboard` returns 200 with the evaluation run, compared models, correct and attempted counts, joint accuracy, latency and failure rate. In Playwright MCP verify the read-only leaderboard shows the same rankings and sample sizes. Before the first evaluation it shows an empty state.

## 6. Decide whether to expand straight-through handling

Start with the handlers' unaided workflow as the baseline. Time review of comparable cases with and without assistance, recording case mix and corrections. Use queue cases for development. Access evals/ only on explicit authorization for evaluation. Score frozen outputs in a separate runner, using synthetic labels in automated tests. For an authorized held-out run, stage only claim inputs in an isolated evaluation environment. Keep labels with the scorer and held-out claims out of the pilot queue.

- [x] `npm run check` passes end to end. A synthetic scoring fixture with a correct outcome and an incorrect payout scores them separately. An approved claim awaiting sign-off counts as approve.
- [ ] For each model and routing mode, report sample sizes, exact decision and payout agreement, citation correctness, valid tool calls, latency and failure rate. Also report straight-through share, handler correction rate and median handler review time. Break out cases that depend on the omitted manual. Inspect one disagreement with a handler.
- [ ] Rank models on the same development claims, evidence and instruction version. Count a success when the decision matches and any approved payout matches to the cent. Include failed attempts in the denominator. Break accuracy ties by latency. Publish aggregate scores with the resolved model identity when available. Treat close rankings on 25 claims as provisional and use claim-specific preferences only when repeated comparisons support them.
- [ ] In isolated replay, give a higher-ranked model the original inputs for verified misses by lower-ranked models. Keep the first proposal, reference answer and selection reason out of its prompt. Report misses recovered out of misses replayed. Replay a sample of initially correct answers as well and report errors introduced. Keep both attempts for scoring. Replays and sampled assessments cannot update the claim or its payment.
- [ ] Compare a single-model baseline, distributed single assessments, selective second assessments and parallel assessment of every claim on the same queue under the same quota settings. Record time to clear the queue, requests per claim, rate-limit events, p95 claim latency, correct decisions with correct payouts and referrals. Choose the fastest configuration that meets the agreed quality and review targets.
- [ ] Before inspecting held-out results, agree with claims operations on acceptable error rates and review-time savings. Freeze the configuration, score once, and show counts alongside percentages for the 25 held-out cases. Any unauthorized or duplicate payment blocks expansion. If evidence is inconclusive, retain handler review and document which cases need further testing.

Phase 6 implementation and synthetic checks are recorded in STATUS.md. The remaining checkboxes require measured pilot results and claims-operations input. The routing simulator reports estimated times.
