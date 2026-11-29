# Process

## Working directories

Paths in this document are relative to the Git repository root.

- The repository root owns the Python environment. Keep `pyproject.toml` and `uv.lock` there and run `uv sync` there.
- `undercover/` is the npm project root. Keep its `package.json`, `package-lock.json`, npm scripts, and project-local `node_modules/` there. Declare dashboard, test, and development dependencies in that package. Do not add a repository-root npm package or enroll `undercover/` in a parent npm workspace.
- Run all npm commands from `undercover/`, including installs, dependency updates, and scripts. From the repository root, the equivalent form is `npm --prefix ./undercover <command>`.
- Write cross-platform package scripts using `uv run` commands or Node.js `.mjs` files. Scripts that launch Python must use the root Python project. Where Python tools depend on the working directory, set the child process working directory to the repository root.

## Setup and development

From the repository root, run:

```powershell
uv sync
cd undercover
npm install
npm run dev
```

The npm install step must configure the repository's pre-commit hook. Keep the hook source in `undercover/`. The hook runs from the Git repository root and must invoke the package checks with `npm --prefix ./undercover run <script-name>`, using the actual pre-commit script name.

`npm run dev` starts the backend and dashboard. All unprefixed npm commands below assume the current directory is `undercover/`.

## Checks

`npm run check` runs the complete suite:

- Python — Ruff lint and formatting checks, Pyright, and pytest with a minimum of 80% coverage.
- TypeScript — ESLint, Prettier, tsc, and Vitest with a minimum of 80% coverage.
- End to end — Playwright tests.

The pre-commit hook runs formatting, linting, type checking, and unit tests on every commit.

## Planning

When asked to plan, write only `undercover/docs/PLAN.md` and wait for an implementation request. Split the work into phases that build on each other, usually five or six. For each phase, explain the approach and list verifiable success criteria as checkboxes. Specify the relevant commands and expected results, API requests and responses, and browser checks using the Playwright MCP server.

## Implementation

When asked to implement a plan, complete every phase in order. For each phase:

1. Implement the change and add tests. Use stub models in tests. Never call a live model.
2. Verify every success criterion and fix failures.
3. Mark verified criteria complete in `undercover/docs/PLAN.md` and update `undercover/docs/STATUS.md`.
4. Commit the phase. If the hook fails, fix the failure and retry the commit.

Outside a plan, add tests with each change, verify it, update the status document, and commit. Run `npm run check` before handing over implemented work and report its results.

## Repository rules

- Never bypass the pre-commit hook or push commits.
- Never lower a threshold, disable a rule, or exclude a file to make checks pass. If a rule appears incorrect, stop and ask.
- Open `undercover/data/evals/` only when explicitly asked.
