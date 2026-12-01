# Pilot implementation

The FastAPI health route, agent service check and React service-status page are running. From the repository root run `uv sync`, then from undercover/ run `npm install` and `npm run dev`. Run `npm run check` there for the full suite.

Phase 1 passed on Python 3.12 and Node 26 with 2 Python tests, 4 frontend tests and one Playwright Chromium workflow. Python and TypeScript line coverage were both 100%. Browser verification used the installed Playwright runner.
