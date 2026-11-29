# Status

A hello-world skeleton with every check in place:

- `undercover/backend/`: one route, `GET /api/health`
- `undercover/agent/`: the entry point `run(claim_id, thread_id)`, with one tool that calls the health route
- `undercover/dashboard/`: one page that shows whether the backend is up
- `undercover/e2e/`: one test of that page

Nothing of UnderCover is built yet. Update this file as you build.