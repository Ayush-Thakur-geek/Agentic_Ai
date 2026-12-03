"""Shared model availability, probe scheduling and failure quarantine."""

import asyncio
import os
from collections.abc import Awaitable, Callable
from email.utils import parsedate_to_datetime
from time import time
from typing import Literal

import httpx
from openai import APIError
from pydantic import BaseModel

from .routing import Candidate, Capacity

BASE_URLS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
}
Probe = Callable[[Candidate], Awaitable[None]]
MODEL_ERRORS = (APIError, httpx.HTTPError, TimeoutError, ValueError, KeyError)
CREDIT_STATUS = 402
RATE_STATUS = 429


class Availability(BaseModel):
    state: Literal["unknown", "healthy", "unhealthy", "limit_exceeded"] = "unknown"
    checked_at: float | None = None
    retry_at: float = 0
    reason: str = ""
    generation: int = 0


async def probe(model: Candidate, timeout_seconds: float = 20) -> None:
    """Verify a model can produce a small response without claim data."""
    key = os.environ[model.provider.upper() + "_API_KEY"]
    async with httpx.AsyncClient(
        base_url=BASE_URLS[model.provider], timeout=timeout_seconds
    ) as client:
        response = await client.post(
            "/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model.model,
                "messages": [
                    {
                        "role": "user",
                        "content": "Output exactly OK. Do not explain.",
                    }
                ],
                "max_tokens": 128,
                "stream": False,
            },
        )
        response.raise_for_status()
        payload = response.json()
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if (
            not isinstance(choices, list)
            or not choices
            or not isinstance(choices[0], dict)
        ):
            raise ValueError("Probe returned no choices")
        message = choices[0].get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str) and content.strip():
            return
        # A token-limited reasoning response still proves the endpoint can infer.
        if isinstance(message, dict) and choices[0].get("finish_reason") == "length":
            reasoning = message.get("reasoning") or message.get("reasoning_content")
            if isinstance(reasoning, str) and reasoning.strip():
                return
        raise ValueError("Probe returned no text")


def error_details(exc: Exception) -> tuple[int | None, dict, dict]:
    response = getattr(exc, "response", None)
    body = getattr(exc, "body", None)
    if response is not None and body is None:
        try:
            body = response.json()
        except ValueError:
            body = {}
    body = body if isinstance(body, dict) else {}
    error = body.get("error", body)
    return (
        getattr(response, "status_code", None),
        error if isinstance(error, dict) else {},
        dict(response.headers) if response is not None else {},
    )


def retry_after(headers: dict, now: float) -> float:
    value = headers.get("retry-after", "0")
    try:
        return max(0, float(value))
    except ValueError:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - now)
        except (ValueError, TypeError, OverflowError):
            return 0


def classification(
    exc: Exception,
) -> tuple[Literal["unhealthy", "limit_exceeded"], bool, dict]:
    status, error, headers = error_details(exc)
    metadata = error.get("metadata") or {}
    upstream = bool(metadata.get("provider_name")) and (
        "upstream" in str(metadata.get("raw", "")).lower()
        or str(metadata.get("provider_code")) == str(RATE_STATUS)
    )
    source = metadata.get("limit_source")
    message = str(error.get("message", "")).lower()
    exhausted = (
        (status == CREDIT_STATUS and source != "openrouter_in_flight_budget")
        or source
        in {
            "openrouter_key_limit",
            "openrouter_credits",
            "openrouter_guardrail_budget",
            "openrouter_workspace_budget",
        }
        or error.get("code")
        in {"insufficient_quota", "quota_exceeded", "credits_exhausted"}
        or any(
            phrase in message
            for phrase in (
                "insufficient credits",
                "credits exhausted",
                "credit limit exceeded",
                "daily quota exceeded",
                "daily request limit exceeded",
                "free-models-per-day",
            )
        )
    )
    state = "limit_exceeded" if exhausted else "unhealthy"
    shared = (exhausted or status == RATE_STATUS) and not upstream
    return state, shared, headers


class ModelHealth:
    def __init__(
        self,
        capacity: Capacity,
        prober: Probe | None = None,
        clock: Callable[[], float] = time,
    ):
        self.capacity = capacity
        self.config = capacity.config
        self.prober = prober
        self.clock = clock
        self.entries = {capacity.key(m): Availability() for m in self.config.models}
        self.tasks: dict[str, asyncio.Task] = {}
        self.runner: asyncio.Task | None = None
        self.changed = asyncio.Event()
        self.save: Callable[[dict], None] | None = None

    def snapshot(self) -> dict:
        return {key: entry.model_dump() for key, entry in self.entries.items()}

    def restore(self, snapshot: dict) -> None:
        for key, data in snapshot.items():
            if key in self.entries:
                entry = Availability.model_validate(data)
                if entry.state == "healthy":
                    entry = Availability()
                self.entries[key] = entry

    def notify(self) -> None:
        if self.save:
            self.save(self.snapshot())
        self.changed.set()

    def healthy(self) -> list[Candidate]:
        return [
            m
            for m in self.config.models
            if self.entries[self.capacity.key(m)].state == "healthy"
        ]

    def start(self) -> None:
        if self.runner is None or self.runner.done():
            self.runner = asyncio.create_task(self.monitor())

    def prepare_batch(self) -> None:
        for key, entry in self.entries.items():
            if entry.state == "healthy":
                self.entries[key] = Availability(generation=entry.generation + 1)
        self.notify()
        self.start()

    async def monitor(self) -> None:
        while True:
            self.changed.clear()
            self.schedule_due()
            due = [
                e.retry_at
                for key, e in self.entries.items()
                if e.state != "healthy" and key not in self.tasks
            ]
            delay = max(0.01, min(due, default=self.clock() + 60) - self.clock())
            try:
                async with asyncio.timeout(min(60, delay)):
                    await self.changed.wait()
            except TimeoutError:
                pass

    def schedule_due(self) -> None:
        for model in self.config.models:
            key = self.capacity.key(model)
            entry = self.entries[key]
            if (
                entry.state != "healthy"
                and entry.retry_at <= self.clock()
                and key not in self.tasks
            ):
                self.tasks[key] = asyncio.create_task(self.check(model))

    async def wait_ready(self) -> None:
        if not self.config.models:
            raise ValueError("Configure models before processing claims")
        self.start()
        while not self.healthy():
            self.changed.clear()
            await self.changed.wait()

    async def check(self, model: Candidate) -> None:
        key = self.capacity.key(model)
        generation = self.entries[key].generation
        try:
            if self.entries[key].retry_at > self.clock():
                return
            async with self.capacity.acquire(model):
                if self.entries[key].generation != generation:
                    return
                async with asyncio.timeout(self.config.probe_timeout_seconds):
                    if self.prober:
                        await self.prober(model)
                    else:
                        await probe(model, self.config.probe_timeout_seconds)
            if self.entries[key].generation == generation:
                self.entries[key] = Availability(
                    state="healthy", checked_at=self.clock(), generation=generation
                )
                self.notify()
        except MODEL_ERRORS as exc:
            if self.entries[key].generation == generation:
                self.fail(model, exc)
        finally:
            self.tasks.pop(key, None)
            self.changed.set()

    def fail(self, model: Candidate, exc: Exception) -> None:
        state, shared, headers = classification(exc)
        if self.entries[self.capacity.key(model)].state == "limit_exceeded":
            state = "limit_exceeded"
        interval = (
            self.config.limit_retry_seconds
            if state == "limit_exceeded"
            else self.config.unhealthy_retry_seconds
        )
        delay = max(interval, retry_after(headers, self.clock()))
        targets = (
            [m for m in self.config.models if m.provider == model.provider]
            if shared
            else [model]
        )
        for target in targets:
            key = self.capacity.key(target)
            entry = self.entries[key]
            # An older in-flight request cannot shorten an account credit cooldown.
            if entry.state == "limit_exceeded" and entry.retry_at > self.clock():
                continue
            self.entries[key] = Availability(
                state=state,
                checked_at=self.clock(),
                retry_at=self.clock() + delay,
                reason=self.reason(exc),
                generation=entry.generation + 1,
            )
        if shared or isinstance(exc, (httpx.HTTPStatusError, APIError)):
            self.capacity.throttle(model, delay, upstream=not shared)
        self.notify()

    @staticmethod
    def reason(exc: Exception) -> str:
        status, error, _ = error_details(exc)
        if status:
            code = error.get("code")
            return f"HTTP {status}" + (f" code {code}" if code else "")
        if isinstance(exc, ValueError):
            return str(exc) or "Invalid response"
        return type(exc).__name__

    async def close(self) -> None:
        tasks = list(self.tasks.values())
        if self.runner:
            tasks.append(self.runner)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        self.runner = None
