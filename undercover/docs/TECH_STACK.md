# UnderCover tech stack

## Runtime and configuration

- Use Python 3.12 and uv. Manage all Python dependencies in the root `pyproject.toml`.
- Use Node.js 26 for the dashboard and end-to-end tests.
- Load `OPENROUTER_API_KEY`, `GOOGLE_API_KEY` and `NVIDIA_API_KEY` from `undercover/.env`. Keep provider credentials on the server and out of version control.

## Components

| Directory | Technology or contents | Responsibility |
| --- | --- | --- |
| `undercover/backend/` | FastAPI and SQLite | Own claim records, agent instructions, and claim operations. Expose these through the API. |
| `undercover/agent/` | LangChain, using `create_agent` | Process a claim using the tools exposed through the backend API. |
| `undercover/dashboard/` | React, Vite, and TypeScript | Provide the claims handler's interface to the backend. |
| `undercover/e2e/` | Playwright | Test user workflows through the running application. |
| `undercover/data/` | Business data | Supply the initial business records for the backend. |

## Backend API contract

- Give every API operation an explicit, unique `operation_id` and a one-line docstring describing its purpose.
- Make every declared operation input required. If two actions need different inputs, define separate operations.
- Expose payment as its own operation. Require the claim identifier and payment amount. Approving a claim must never trigger payment implicitly.

## Agent contract

- Provide one entry point that requires `claim_id` and `thread_id`. Use the former to identify the claim and the latter to identify the agent conversation.
- Retrieve claims and claim-handling instructions exclusively through the backend API. Route claim updates and payments through that API as well. Do not give the agent direct SQLite or filesystem access to business records.
- `undercover/data/evals/` contains the evaluation answer key. Exclude it from seed imports, agent tools, prompts, retrieval indexes, and all other model-visible context. Only the evaluation runner may use it to score outputs.

## Model routing

Use OpenRouter as the default provider. Keep provider selection, model identifiers, and fallback order in configuration so changing models requires no change to claim-handling logic. Support NVIDIA-hosted free models through a separately configured provider when used directly.

Candidate identifiers supplied for this project include `gemini-3.8-flash`, `openrouter/free`, `moonshotai/kimi-k3.1-pro`, `mistralai/mistral-large-4-1t-a52b`, and `stepfun-ai/step-5-preview`. Verify each identifier, its availability, pricing, and required tool support with the selected provider before enabling it.

- **Fallback mode.** Start with the preferred model. On a timeout, rate limit, provider outage, or invalid response, try the next configured model within a bounded request deadline.
- **Concurrent mode.** Allow a bounded set of models to propose a next action against the same claim context. Candidates may read from the API. Only the coordinating agent may execute a selected state-changing action. Enforce idempotency for payment so retries cannot pay a claim twice.
- **Selection.** Reject proposals that fail schema or business-rule checks. Prefer models with stronger measured results on representative claims, and use latency to break ties among equally ranked valid proposals. If valid proposals disagree about a consequential action, such as whether or how much to pay, send the claim for handler review. If no valid proposal arrives within the deadline, leave the claim unchanged for that step and report the failure.
- **Evaluation.** Compare decision accuracy, valid tool calls, latency, and failure rate by model and routing mode. Use those measurements to tune model preference and concurrency.
