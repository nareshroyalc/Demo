"""Optional MLflow tracing: one trace per question (tags: pseudonymous user, role, persona, thread, engine),
child spans per tool call and per RBAC decision, token usage on the trace. If mlflow is missing or
MLFLOW_ENABLED=false, every helper is a no-op and the app works unchanged.

UI:  mlflow ui --backend-store-uri sqlite:///mlruns/mlflow.db
"""
from __future__ import annotations

import contextlib
import hashlib
import os
from typing import Any

from . import config

_state: dict[str, Any] = {"ready": None, "mlflow": None}


def _mlflow():
    if _state["ready"] is None:
        _state["ready"] = False
        if os.getenv("MLFLOW_ENABLED", "true").strip().lower() in ("0", "false", "off", "no"):
            return None
        try:
            import mlflow

            config.MLRUNS_DIR.mkdir(parents=True, exist_ok=True)
            uri = os.getenv("MLFLOW_TRACKING_URI", "").strip() or f"sqlite:///{(config.MLRUNS_DIR / 'mlflow.db').as_posix()}"
            mlflow.set_tracking_uri(uri)
            mlflow.set_experiment(os.getenv("MLFLOW_EXPERIMENT", "brightline-agent"))
            if os.getenv("MLFLOW_LANGCHAIN_AUTOLOG", "true").lower() not in ("0", "false", "off"):
                with contextlib.suppress(Exception):
                    mlflow.langchain.autolog()  # LLM + LangGraph node spans (token usage) nest under our turn span
            _state["mlflow"], _state["ready"] = mlflow, True
        except Exception as e:
            print(f"observability: MLflow unavailable ({type(e).__name__}); tracing off", flush=True)
    return _state["mlflow"]


def pseudonym(user_id: str | None) -> str:
    salt = os.getenv("TRACE_USER_SALT", "brightline")
    return hashlib.sha256(f"{salt}:{user_id}".encode()).hexdigest()[:12] if user_id else "service"


class _Noop:
    trace_id = None

    def set_outputs(self, *_a, **_k): ...
    def set_attributes(self, *_a, **_k): ...


@contextlib.contextmanager
def span(name: str, span_type: str = "UNKNOWN", inputs: dict | None = None):
    m = _mlflow()
    if not m:
        yield _Noop()
        return
    try:
        cm = m.start_span(name=name, span_type=span_type)
        sp = cm.__enter__()
    except Exception:
        yield _Noop()
        return
    try:
        if inputs is not None:
            sp.set_inputs(inputs)
        yield sp
    finally:
        cm.__exit__(None, None, None)


def trace_id() -> str | None:
    m = _mlflow()
    try:
        return m.get_active_trace_id() if m else None
    except Exception:
        return None


def rbac_event(tool: str, decision: str, roles: list[str], meta: dict) -> None:
    with span(f"rbac.{decision.lower()}", "GUARDRAIL", {"tool": tool}) as sp:
        sp.set_attributes({"decision": decision, "roles": ",".join(roles), **{k: str(v) for k, v in meta.items()}})


@contextlib.contextmanager
def turn(question: str, user: dict, persona: str, thread_id: str | None, engine: str,
         provider: str | None = None, model: str | None = None):
    """Root span for one question. Yields a holder; call holder.finish(result) with the agent result."""
    holder = _Noop()
    with span("agent_turn", "AGENT", {"question": question}) as sp:
        m = _mlflow()
        if m and not isinstance(sp, _Noop):
            with contextlib.suppress(Exception):
                m.update_current_trace(tags={"user": pseudonym(user.get("id")), "role": ",".join(user.get("roles", [])),
                                             "persona": persona, "thread_id": thread_id or "", "engine": engine,
                                             "provider": provider or "", "model": model or ""})
            holder.trace_id = trace_id()

            def finish(result: dict) -> None:
                u = result.get("usage") or {}
                sp.set_outputs({"answer": result.get("answer", "")})
                with contextlib.suppress(Exception):
                    m.update_current_trace(tags={k: str(u.get(k, 0)) for k in ("calls", "prompt_tokens", "output_tokens")})
            holder.finish = finish
        else:
            holder.finish = lambda _r: None
        yield holder
