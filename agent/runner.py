"""Run / resume the LangGraph agent and mirror its state into AgentLoopExecution rows."""
from __future__ import annotations

import logging
import threading
import uuid

from django.conf import settings
from django.db import close_old_connections
from langgraph.types import Command

from core.models import AgentLoopExecution, ResourceNodePlot

from .graph import build_graph

log = logging.getLogger(__name__)
_GRAPH = None
_POOL = None
_lock = threading.Lock()


def get_checkpointer():
    """PostgresSaver when the domain DB is Postgres (spec requirement), MemorySaver otherwise."""
    global _POOL
    db = settings.DATABASES["default"]
    if db["ENGINE"].endswith("postgresql"):
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        conninfo = f"host={db['HOST']} port={db['PORT']} dbname={db['NAME']} user={db['USER']} password={db['PASSWORD']}"
        _POOL = ConnectionPool(conninfo, max_size=10, kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}, open=True)
        saver = PostgresSaver(_POOL)
        saver.setup()
        return saver
    from langgraph.checkpoint.memory import MemorySaver

    return MemorySaver()


def get_graph():
    global _GRAPH
    with _lock:
        if _GRAPH is None:
            _GRAPH = build_graph(get_checkpointer())
    return _GRAPH


def _sync_execution(execution: AgentLoopExecution, values: dict, interrupted: bool) -> AgentLoopExecution:
    intent = values.get("intent", {}) or {}
    execution.darja_transcript = intent.get("transcript", execution.darja_transcript or "")
    execution.parsed_intent_json = intent
    execution.mcp_tools_invoked = values.get("mcp_calls", [])
    execution.skills_executed = values.get("skills", [])
    execution.reasoning_trace = values.get("trace", [])
    execution.final_recommendation = (values.get("final_recommendation") or "") + (
        f"\n\nDarja SMS: {values['darja_reply']}" if values.get("darja_reply") else "")
    execution.confidence_score = values.get("confidence", 0.0) or 0.0
    if values.get("node_code") and not execution.node_id:
        execution.node = ResourceNodePlot.objects.filter(node_code=values["node_code"]).first()
    if interrupted:
        execution.status = AgentLoopExecution.Status.AWAITING_APPROVAL
    else:
        execution.status = {
            "SETTLED": AgentLoopExecution.Status.SETTLED, "REJECTED": AgentLoopExecution.Status.REJECTED,
            "FAILED": AgentLoopExecution.Status.FAILED,
        }.get(values.get("status"), AgentLoopExecution.Status.ANSWERED if values.get("gate_decision") == "INFO" else AgentLoopExecution.Status.REJECTED)
    execution.save()
    return execution


def _finish(execution, config):
    snap = get_graph().get_state(config)
    return _sync_execution(execution, snap.values, interrupted=bool(snap.next))


def start_run(*, trigger_source: str, text: str = "", audio_path: str | None = None, user=None,
              anomaly_event=None, node=None, thread_id: str | None = None) -> AgentLoopExecution:
    thread_id = thread_id or f"tc-{uuid.uuid4().hex[:12]}"
    execution = AgentLoopExecution.objects.create(
        thread_id=thread_id, trigger_source=trigger_source, darja_transcript=text or "",
        node=node or (anomaly_event.node if anomaly_event else None),
    )
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 40}
    init = {
        "thread_id": thread_id, "execution_id": execution.id, "trigger_source": trigger_source, "input_text": text,
        "audio_path": audio_path, "user_id": user.id if user else None,
        "anomaly_event_id": anomaly_event.id if anomaly_event else None,
        "trace": [], "mcp_calls": [], "skills": [],
    }
    try:
        get_graph().invoke(init, config)
    except Exception as exc:
        log.exception("agent run failed")
        execution.status = AgentLoopExecution.Status.FAILED
        execution.final_recommendation = f"{type(exc).__name__}: {exc}"
        execution.save()
        return execution
    return _finish(execution, config)


def resume_run(execution: AgentLoopExecution, approved: bool, auditor: str = "") -> AgentLoopExecution:
    config = {"configurable": {"thread_id": execution.thread_id}, "recursion_limit": 40}
    get_graph().invoke(Command(resume={"approved": approved, "auditor": auditor}), config)
    return _finish(execution, config)


def start_run_async(**kwargs) -> str:
    """Fire-and-forget (used by the gRPC ingestion path); returns the thread id immediately."""
    thread_id = f"tc-{uuid.uuid4().hex[:12]}"

    def target():
        close_old_connections()
        try:
            start_run(thread_id=thread_id, **kwargs)
        finally:
            close_old_connections()

    threading.Thread(target=target, daemon=True, name=f"agent-{thread_id}").start()
    return thread_id
