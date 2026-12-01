# Pilot implementation

The FastAPI health route, agent service check and React service-status page are running. From the repository root run `uv sync`, then from undercover/ run `npm install` and `npm run dev`. Run `npm run check` there for the full suite.

Phase 1 passed on Python 3.12 and Node 26 with 2 Python tests, 4 frontend tests and one Playwright Chromium workflow. Python and TypeScript line coverage were both 100%. Browser verification used the installed Playwright runner.

Phase 2 provides the 25-claim SQLite queue, full linked evidence, and read-only wording, instructions and handler APIs. Tests verified restart preservation, seed isolation and OpenAPI operation metadata.

Phase 3 implements separate approve, decline, refer, sign-off and simulated payment operations. Passed boundary, competing start, concurrent payment and retry tests. The full suite passed with 8 Python tests, 4 frontend tests and one Chromium workflow.

The phase 4 dispatcher runs inside a single API worker. Start a claim with POST /api/claims/{claim_id}/process or start the waiting queue with POST /api/queue/process. Reposting an unfinished claim resumes its thread. SQLite retains decisions, receipts and events. Quota counters cover requests from this running dispatcher and reset on restart.

The initial provider order in undercover/agent/models.json is provisional. On December 1, 2026, the OpenRouter catalog listed all three configured identifiers as free and tool-capable, and the key metadata endpoint confirmed free-tier access. The dispatcher uses conservative local limits of 10 RPM shared and 5 RPM per model. Configure different verified models and quotas with UNDERCOVER_ROUTING JSON in undercover/.env. Direct NVIDIA candidates use provider "nvidia" and a separately verified provider_rpm entry. Credentials stay in undercover/.env. Metadata verification used no inference requests. See [provider limits](https://openrouter.ai/docs/api/reference/limits).

Phase 5 adds the claim queue, live activity, full evidence, decisions, sign-off and separate payment, instructions and the model leaderboard. Five automated Chromium workflows passed against a temporary SQLite database with delayed stub models, including failure recovery and a $1,000.01 approval.
