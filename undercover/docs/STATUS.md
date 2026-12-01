# Pilot implementation

The FastAPI health route, agent service check and React service-status page are running. From the repository root run `uv sync`, then from undercover/ run `npm install` and `npm run dev`. Run `npm run check` there for the full suite.

Phase 1 passed on Python 3.12 and Node 26 with 2 Python tests, 4 frontend tests and one Playwright Chromium workflow. Python and TypeScript line coverage were both 100%. Browser verification used the installed Playwright runner.

Phase 2 provides the 25-claim SQLite queue, full linked evidence, and read-only wording, instructions and handler APIs. Tests verified restart preservation, seed isolation and OpenAPI operation metadata.

Phase 3 implements separate approve, decline, refer, sign-off and simulated payment operations. Passed boundary, competing start, concurrent payment and retry tests. The full suite passed with 8 Python tests, 4 frontend tests and one Chromium workflow.
