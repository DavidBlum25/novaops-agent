"""Langfuse instrumentation (Lesson 11). The traces ARE the submission, so every turn carries:
caller id + group, chosen scope, visible tools, tool sequence, terminal status and a request id that
survives MCP calls and workflow resumes. Spans are named classify -> scope -> gather -> act -> answer.

Without LANGFUSE_* env vars everything degrades to a no-op, so tests and offline runs work unchanged.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator

_lf = None
_tried = False


def enabled() -> bool:
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))


def client():
    global _lf, _tried
    if _lf is None and not _tried:
        _tried = True
        if enabled():
            from langfuse import get_client
            _lf = get_client()
    return _lf


class _Noop:
    trace_id: str | None = None

    def update(self, **_: Any) -> None:
        pass


@contextmanager
def trace(name: str, *, caller_id: str, caller_group: str, workflow: str, thread_id: str, request_id: str,
          input: Any, metadata: dict | None = None, tags: list[str] | None = None) -> Iterator[Any]:
    lf = client()
    if lf is None:
        h = _Noop()
        yield h
        return
    with lf.start_as_current_span(name=name, input=input, metadata={**(metadata or {}), "request_id": request_id}) as span:
        lf.update_current_trace(
            name=name, user_id=caller_id, session_id=thread_id, input=input,
            metadata={"caller_id": caller_id, "caller_group": caller_group, "scope": workflow,
                      "request_id": request_id, **(metadata or {})},
            tags=[workflow] + (tags or []),
        )

        class H:
            trace_id = lf.get_current_trace_id()

            @staticmethod
            def update(**kw):
                meta = kw.pop("metadata", None)
                if meta:
                    lf.update_current_trace(metadata=meta)
                if kw:
                    lf.update_current_trace(**kw)
                    span.update(**{k: v for k, v in kw.items() if k in ("output",)})

        yield H


@contextmanager
def span(name: str, **metadata: Any) -> Iterator[Any]:
    lf = client()
    if lf is None:
        yield _Noop()
        return
    with lf.start_as_current_span(name=name, metadata=metadata or None) as s:
        yield s


@contextmanager
def generation(name: str, *, model: str, input: Any) -> Iterator[Any]:
    lf = client()
    if lf is None:
        yield _Noop()
        return

    with lf.start_as_current_observation(name=name, as_type="generation", model=model, input=input) as g:
        class G:
            @staticmethod
            def update(output=None, usage=None):
                kw: dict[str, Any] = {"output": output}
                if usage and any(v is not None for v in usage.values()):
                    kw["usage_details"] = {k: v for k, v in usage.items() if v is not None}
                g.update(**kw)

        yield G


def flush() -> None:
    lf = client()
    if lf is not None:
        lf.flush()
