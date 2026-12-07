from __future__ import annotations

import operator
from typing import Annotated, Any, Optional, TypedDict


class AgentState(TypedDict, total=False):
    # identity / input
    thread_id: str
    execution_id: int
    trigger_source: str  # Darja_SMS | Darja_Voice | gRPC_Anomaly | Scheduled_Audit
    input_text: str
    audio_path: Optional[str]
    user_id: Optional[int]
    anomaly_event_id: Optional[int]
    # derived
    intent: dict[str, Any]
    node_code: Optional[str]
    governorate: Optional[str]
    plan: list[str]
    context: dict[str, Any]
    ml_verdict: dict[str, Any]
    allocation: dict[str, Any]
    quota_check: dict[str, Any]
    proposed_m3: float
    replans: int
    gate_decision: str  # COMPLIANT | REPLAN | NEEDS_APPROVAL | REJECT
    approval: dict[str, Any]
    zk: dict[str, Any]
    tx: dict[str, Any]
    final_recommendation: str
    darja_reply: str
    confidence: float
    status: str
    error: Optional[str]
    # append-only logs (reducers)
    trace: Annotated[list[dict], operator.add]
    mcp_calls: Annotated[list[dict], operator.add]
    skills: Annotated[list[dict], operator.add]
