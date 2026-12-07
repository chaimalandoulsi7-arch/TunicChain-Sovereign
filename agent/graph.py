"""TunicChain cyclic LangGraph agent (Plan-and-Solve + ReAct self-correction + human/contract gate).

  intake -> planner -> mcp_context -> ml_verify -> allocate -> policy_gate
     policy_gate --COMPLIANT------> zk_prover -> settle -> respond -> END
     policy_gate --REPLAN---------> replan -> policy_gate          (self-correction loop)
     policy_gate --NEEDS_APPROVAL-> human_gate (interrupt) -> zk_prover | escalate
     policy_gate --REJECT---------> escalate -> respond -> END
     policy_gate --INFO-----------> respond -> END                   (quota / status questions)

State is persisted after every node by the checkpointer (PostgresSaver on Postgres, MemorySaver
otherwise), so an interrupted run (auditor approval) resumes exactly where it stopped.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta

from django.conf import settings
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from mcp_server.client import MCPToolClient
from skills import DarjaDialectParserSkill, SoilTelemetryAnomalySkill, ZKWaterComplianceProverSkill
from streaming.broadcast import publish

from . import llm
from .state import AgentState

log = logging.getLogger(__name__)
_mcp = MCPToolClient()


# --------------------------------------------------------------------------- helpers
def _step(state: AgentState, node: str, thought: str, **data) -> dict:
    entry = {"node": node, "thought": thought, "t": round(time.time(), 3), **data}
    publish("agent", "agent.step", {"thread_id": state.get("thread_id"), **entry})
    return entry


def _mcp_call(kind: str, name: str, args: dict | None = None):
    t0 = time.perf_counter()
    if kind == "resource":
        out = _mcp.read_resource(name)
    else:
        out = _mcp.call_tool(name, args or {})
    return out, {"type": kind, "name": name, "args": args or {}, "ms": round((time.perf_counter() - t0) * 1000, 1)}


def _skill_log(res) -> dict:
    return {"skill": res.skill, "ok": res.ok, "ms": res.duration_ms, "error": res.error}


# --------------------------------------------------------------------------- nodes
def intake(state: AgentState) -> dict:
    """1. Intake & Darja node: parse voice/SMS, or translate a gRPC anomaly into an intent."""
    from core.models import AnomalyAndForecastEvent, ResourceNodePlot

    skills, out = [], {}
    if state.get("anomaly_event_id"):
        ev = AnomalyAndForecastEvent.objects.select_related("node__coop").get(pk=state["anomaly_event_id"])
        intent = {
            "intent": "REPORT_LEAK" if ev.anomaly_type in {"PIPE_BURST", "WATER_THEFT"} else "REPORT_HEAT_STRESS",
            "confidence": 0.9, "source": "IsolationForest", "anomaly_type": ev.anomaly_type, "severity": ev.severity,
            "requested_volume_m3": None, "urgent": ev.severity == "CRITICAL",
        }
        out = {"intent": intent, "node_code": ev.node.node_code, "governorate": ev.node.coop.governorate}
        thought = f"gRPC anomaly {ev.anomaly_type}/{ev.severity} on {ev.node.node_code}: verify and act."
    else:
        skill = DarjaDialectParserSkill(
            transcribe_fn=llm.transcribe_audio if state.get("audio_path") else None,
            llm_fn=llm.darja_llm_fn if llm.provider() != "offline" else None,
        )
        res = skill.execute({"text": state.get("input_text"), "audio_path": state.get("audio_path")})
        skills.append(_skill_log(res))
        if not res.ok:
            return {"error": res.error, "status": "FAILED", "skills": skills,
                    "trace": [_step(state, "intake", f"Darja parsing failed: {res.error}")]}
        intent = res.output
        node_code = intent.get("node_code")
        node = None
        if node_code:
            node = ResourceNodePlot.objects.select_related("coop").filter(node_code=node_code).first()
        if node is None and state.get("user_id"):
            node = ResourceNodePlot.objects.select_related("coop").filter(owner_id=state["user_id"]).first()
        if node is None:
            return {"intent": intent, "error": "no plot found for this message", "status": "FAILED", "skills": skills,
                    "trace": [_step(state, "intake", "Could not resolve a plot (node_code) for the farmer.")]}
        out = {"intent": intent, "node_code": node.node_code, "governorate": node.coop.governorate}
        thought = f"Darja intent {intent['intent']} (conf {intent['confidence']}) for plot {node.node_code}."
    return {**out, "skills": skills, "replans": 0, "trace": [_step(state, "intake", thought, intent=out["intent"])]}


def planner(state: AgentState) -> dict:
    """2. Plan-and-Solve: the LLM writes an explicit plan before acting (deterministic fallback)."""
    intent = state["intent"]["intent"]
    default = {
        "REQUEST_IRRIGATION": ["read quota policy & plot profile (MCP)", "verify telemetry (ML skill)",
                               "compute ET budget (MCP tool)", "check quota compliance", "prove & settle on-chain", "reply in Darja"],
        "REPORT_LEAK": ["read plot telemetry (MCP)", "confirm leak with IsolationForest skill", "cap allocation to protect aquifer",
                        "request auditor approval if critical", "anchor compliance proof", "alert farmer and auditor"],
        "CHECK_QUOTA": ["read plot profile and today's consumption (MCP)", "compute remaining quota", "reply in Darja"],
    }.get(intent, ["read context (MCP)", "verify telemetry (ML skill)", "compute ET budget", "check compliance", "settle", "reply"])
    plan = llm.ask_json(
        "You are the planning module of a Tunisian water-cooperative agent. Write a short ordered plan (4-7 steps) using these "
        "capabilities: MCP resources (quota policy, plot profile, telemetry history, weather), MCP tools "
        "(calculate_evapotranspiration_budget, check_quota_compliance), skills (SoilTelemetryAnomalySkill, "
        'ZKWaterComplianceProverSkill), smart contract settlement. Return {"plan": ["step", ...]}.',
        f"Intent: {state['intent']}\nPlot: {state['node_code']} in {state['governorate']}",
    )
    steps = plan.get("plan") if isinstance(plan, dict) and plan.get("plan") else default
    return {"plan": steps, "trace": [_step(state, "planner", f"Plan ({llm.model_name()}): " + " -> ".join(steps), plan=steps)]}


def mcp_context(state: AgentState) -> dict:
    """3. Context via the custom MCP server (resources = read-only domain knowledge)."""
    calls, ctx = [], {}
    for key, uri in {
        "policy": f"water://governorate/{state['governorate']}/aquifer-quota",
        "profile": f"water://node/{state['node_code']}/profile",
        "history": f"water://node/{state['node_code']}/telemetry-history",
        "weather": f"water://governorate/{state['governorate']}/weather",
    }.items():
        out, log_ = _mcp_call("resource", uri)
        ctx[key], _ = out, calls.append(log_)
    latest, log_ = _mcp_call("tool", "get_latest_telemetry", {"node_code": state["node_code"]})
    calls.append(log_)
    ctx["latest"] = latest["latest"]
    n = len(ctx["history"]["readings"])
    return {
        "context": ctx, "mcp_calls": calls,
        "trace": [_step(state, "mcp_context", f"MCP: policy {ctx['policy']['tier']}, quota {ctx['profile']['daily_quota_m3']} m3/day, {n} readings, weather={'yes' if ctx['weather'].get('available') else 'no'}.")],
    }


def ml_verify(state: AgentState) -> dict:
    """4. ML verification with SoilTelemetryAnomalySkill (IsolationForest + Z-score + rules)."""
    readings = state["context"]["history"]["readings"]
    if not readings:
        verdict = {"is_anomalous": False, "severity": "NONE", "anomaly_type": None, "forecast": {}, "latest": {}}
        return {"ml_verdict": verdict, "trace": [_step(state, "ml_verify", "No telemetry available - skipping ML.")]}
    res = SoilTelemetryAnomalySkill().execute(
        {"node_code": state["node_code"], "readings": readings, "area_ha": state["context"]["profile"]["area_ha"]}
    )
    verdict = res.output if res.ok else {"is_anomalous": False, "severity": "NONE", "error": res.error, "forecast": {}, "latest": {}}
    thought = (f"ML verdict: {verdict.get('severity')} {verdict.get('anomaly_type') or ''} "
               f"(IF={verdict.get('isolation_forest_score')}, z={verdict.get('rolling_z_score')}), "
               f"24h deficit forecast {verdict.get('forecast', {}).get('deficit_m3')} m3.")
    return {"ml_verdict": verdict, "skills": [_skill_log(res)], "trace": [_step(state, "ml_verify", thought)]}


def allocate(state: AgentState) -> dict:
    """5. ReAct act-step: MCP tools compute the ET budget and check today's quota."""
    ctx, verdict = state["context"], state["ml_verdict"]
    latest = verdict.get("latest") or {k: v["value"] for k, v in ctx.get("latest", {}).items()}
    weather = ctx.get("weather", {})
    quota = ctx["profile"]["daily_quota_m3"]
    args = {
        "soil_moisture_pct": float(latest.get("MOISTURE", 50.0)),
        "temp_c": float(weather.get("temp_max_c") or latest.get("TEMP", 30.0)),
        "humidity_pct": float(weather.get("humidity_pct") or 40.0),
        "max_quota": float(quota), "area_ha": float(ctx["profile"]["area_ha"]),
        **({"et0_mm": float(weather["et0_mm"])} if weather.get("available") else {}),
    }
    budget, c1 = _mcp_call("tool", "calculate_evapotranspiration_budget", args)
    requested = state["intent"].get("requested_volume_m3")
    proposed = float(requested) if requested else float(budget["recommended_allocation"])
    if verdict.get("anomaly_type") in {"PIPE_BURST", "WATER_THEFT"}:
        proposed = 0.0  # leak/theft: shut the valve until the auditor clears it
    qc, c2 = _mcp_call("tool", "check_quota_compliance", {"node_code": state["node_code"], "requested_m3": proposed})
    thought = (f"ET budget {budget['raw_need_m3']} m3 (recommended {budget['recommended_allocation']}); proposed {proposed} m3; "
               f"remaining quota today {qc['remaining_m3']} m3.")
    return {"allocation": budget, "quota_check": qc, "proposed_m3": round(proposed, 2), "mcp_calls": [c1, c2],
            "trace": [_step(state, "allocate", thought)]}


def policy_gate(state: AgentState) -> dict:
    """6. Policy / quota gate: decides the conditional edge (no LLM: hard compliance rules)."""
    qc, verdict = state["quota_check"], state["ml_verdict"]
    proposed, remaining = state["proposed_m3"], qc["remaining_m3"]
    max_replans = settings.TUNIC["AGENT_MAX_REPLANS"]
    if state["intent"].get("intent") in {"CHECK_QUOTA", "STATUS"} and not verdict.get("is_anomalous"):
        decision, why = "INFO", f"information request: {remaining} m3 left today, nothing to settle"
    elif proposed > remaining + 1e-9:
        decision = "REPLAN" if state.get("replans", 0) < max_replans and remaining > 0 else "REJECT"
        why = f"{proposed} m3 > remaining {remaining} m3"
    elif verdict.get("severity") == "CRITICAL" and settings.TUNIC["AGENT_REQUIRE_HUMAN_APPROVAL"]:
        decision, why = "NEEDS_APPROVAL", "critical anomaly: regional auditor must approve"
    elif verdict.get("severity") == "CRITICAL" and verdict.get("anomaly_type") in {"PIPE_BURST", "WATER_THEFT"} and proposed == 0:
        decision, why = "COMPLIANT", "leak/theft: valve closed (0 m3), anchoring the shut-off decision"
    else:
        decision, why = "COMPLIANT", f"{proposed} m3 <= remaining {remaining} m3"
    return {"gate_decision": decision, "trace": [_step(state, "policy_gate", f"Gate -> {decision}: {why}")]}


def replan(state: AgentState) -> dict:
    """Self-correction loop: re-negotiate / cap the allocation, then go back to the gate."""
    remaining = state["quota_check"]["remaining_m3"]
    new = round(min(state["proposed_m3"] * 0.8, remaining * 0.95), 2)
    qc = {**state["quota_check"], "requested_m3": new, "compliant": new <= remaining}
    return {"proposed_m3": new, "quota_check": qc, "replans": state.get("replans", 0) + 1,
            "trace": [_step(state, "replan", f"Re-plan #{state.get('replans', 0) + 1}: cap allocation to {new} m3.")]}


def human_gate(state: AgentState) -> dict:
    """Human/contract gate: pauses the graph (checkpointed) until an auditor answers."""
    decision = interrupt({
        "question": "Approve settlement?", "node_code": state["node_code"], "proposed_m3": state["proposed_m3"],
        "anomaly": state["ml_verdict"].get("anomaly_type"), "severity": state["ml_verdict"].get("severity"),
    })
    approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
    return {"approval": decision if isinstance(decision, dict) else {"approved": approved},
            "gate_decision": "COMPLIANT" if approved else "REJECT",
            "trace": [_step(state, "human_gate", f"Auditor decision: {'APPROVED' if approved else 'REJECTED'}")]}


def zk_prover(state: AgentState) -> dict:
    """7. ZK commitment prover skill (proof only; settlement happens in the next node)."""
    res = ZKWaterComplianceProverSkill().execute({
        "node_code": state["node_code"], "allocation_m3": state["proposed_m3"],
        "quota_m3": max(state["context"]["profile"]["daily_quota_m3"], 0.1), "governorate": state["governorate"],
        "thread_id": state["thread_id"], "settle": False,
    })
    if not res.ok:
        return {"error": res.error, "gate_decision": "REJECT", "skills": [_skill_log(res)],
                "trace": [_step(state, "zk_prover", f"Proof failed: {res.error}")]}
    z = res.output
    return {"zk": z, "skills": [_skill_log(res)],
            "trace": [_step(state, "zk_prover", f"Commitment {z['zk_commitment_hash'][:18]}..., range proof verified locally={z['locally_verified']}.")]}


def settle(state: AgentState) -> dict:
    """8. Web3.py smart-contract execution + valve trigger + Django receipt."""
    from blockchain.web3_client import LedgerClient
    from core.models import AgentLoopExecution, OnChainZKReceipt, ResourceNodePlot
    from core.signals import receipt_anchored

    z = state["zk"]
    try:
        tx = LedgerClient().anchor_settlement(
            commitment=z["zk_commitment_hash"], range_commitment=z["range_commitment"], range_proof=z["range_proof"],
            governorate=state["governorate"], thread_id=state["thread_id"], quota_units=z["quota_units"], bound_units=z["bound_units"],
        )
    except Exception as exc:
        return {"error": f"on-chain settlement failed: {exc}", "status": "FAILED",
                "trace": [_step(state, "settle", f"Settlement failed: {exc}")]}
    ResourceNodePlot.objects.filter(node_code=state["node_code"]).update(is_valve_or_dispatch_active=state["proposed_m3"] > 0)
    execution = AgentLoopExecution.objects.get(pk=state["execution_id"])
    receipt, _ = OnChainZKReceipt.objects.update_or_create(
        agent_execution=execution,
        defaults=dict(
            zk_commitment_hash=z["zk_commitment_hash"], public_inputs_json=z["public_inputs"], tx_hash=tx["tx_hash"],
            block_number=tx["block_number"], network_name=tx["network_name"][:32], contract_address=tx["contract_address"],
            gas_used=tx["gas_used"], private_opening_json=z["private_opening"], is_verified_on_chain=True,
        ),
    )
    receipt_anchored.send(sender=OnChainZKReceipt, receipt=receipt)
    valve = "OPEN" if state["proposed_m3"] > 0 else "CLOSED"
    return {"tx": tx, "status": "SETTLED", "skills": [{"skill": "ZKWaterComplianceProverSkill.settle", "ok": True, "ms": 0}],
            "trace": [_step(state, "settle", f"Anchored on {tx['network_name']} block {tx['block_number']} tx {tx['tx_hash'][:18]}...; valve {valve}.")]}


def escalate(state: AgentState) -> dict:
    """Violation path: alert the regional auditor (MCP prompt template), no settlement."""
    note = _mcp.get_prompt("auditor_escalation", {
        "node_code": state.get("node_code") or "?", "anomaly_type": str(state.get("ml_verdict", {}).get("anomaly_type")),
        "severity": str(state.get("ml_verdict", {}).get("severity")),
        "details": f"proposed {state.get('proposed_m3')} m3, remaining {state.get('quota_check', {}).get('remaining_m3')} m3, error={state.get('error')}",
    })
    text = llm.ask_text("Tu es l'agent TunicChain.", note) or note
    return {"status": "REJECTED", "final_recommendation": text, "mcp_calls": [{"type": "prompt", "name": "auditor_escalation", "args": {}, "ms": 0}],
            "trace": [_step(state, "escalate", "Escalated to Regional GDA Auditor (no on-chain settlement).")]}


def respond(state: AgentState) -> dict:
    """9. Compose the Darja SMS for the farmer + French rationale; compute confidence."""
    if state.get("status") == "FAILED":
        return {"final_recommendation": state.get("error", "failed"), "confidence": 0.0,
                "trace": [_step(state, "respond", "Run failed.")]}
    intent = state.get("intent", {}).get("intent", "UNKNOWN")
    m3 = state.get("proposed_m3", 0.0)
    tx = (state.get("tx") or {}).get("tx_hash", "")
    if state.get("gate_decision") == "INFO":
        decision = f"info: {state.get('quota_check', {}).get('remaining_m3')} m3 remaining today"
    elif state.get("status") == "SETTLED":
        decision = "valve open" if m3 > 0 else "valve closed (leak/theft suspected)"
    else:
        decision = "rejected / escalated"
    prompt = _mcp.get_prompt("darja_farmer_reply", {"intent": intent, "decision": decision, "allocation_m3": str(m3), "tx_hash": tx})
    reply = llm.ask_text("Tu es l'assistant du GDA, tu réponds en derja tunisienne.", prompt)
    if not reply:
        if state.get("gate_decision") == "INFO":
            reply = f"Ya fallah, ba9ilek {state.get('quota_check', {}).get('remaining_m3')} m3 lyoum 3al parcelle {state['node_code']}."
        elif state.get("status") == "SETTLED" and m3 > 0:
            reply = f"Ya fallah, el vanne mta3 {state['node_code']} t7allet: {m3} m3 lyoum. Reçu blockchain: {tx[:12]}..."
        elif state.get("status") == "SETTLED":
            reply = f"Ya fallah, sakkarna el vanne mta3 {state['node_code']}: fama fuite/sar9a. L'auditeur bech yet3adda."
        else:
            reply = f"Ya fallah, ma najmouch n7ellou el ma tawa ({state['node_code']}): el quota wfé. L'auditeur ba3thnelou."
    conf = round(min(0.99, 0.5 * state.get("intent", {}).get("confidence", 0.5) + 0.3 * (1.0 if state.get("tx") else 0.4)
                     + 0.2 * (1.0 if state.get("ml_verdict", {}).get("severity") != "NONE" or intent == "REQUEST_IRRIGATION" else 0.6)), 3)
    rec = state.get("final_recommendation") or (
        f"[{state.get('status') or state.get('gate_decision')}] {state['node_code']} ({state['governorate']}): allocate {m3} m3 "
        f"(ET need {state.get('allocation', {}).get('raw_need_m3')} m3, quota left {state.get('quota_check', {}).get('remaining_m3')} m3, "
        f"replans {state.get('replans', 0)}). tx={tx or 'none'}"
    )
    return {"darja_reply": reply, "final_recommendation": rec, "confidence": conf,
            "trace": [_step(state, "respond", f"Reply: {reply}")]}


# --------------------------------------------------------------------------- routing
def route_after_intake(state: AgentState) -> str:
    return "respond" if state.get("status") == "FAILED" else "planner"


def route_gate(state: AgentState) -> str:
    return {"COMPLIANT": "zk_prover", "REPLAN": "replan", "NEEDS_APPROVAL": "human_gate", "INFO": "respond"}.get(
        state["gate_decision"], "escalate")


def route_after_human(state: AgentState) -> str:
    return "zk_prover" if state["gate_decision"] == "COMPLIANT" else "escalate"


def route_after_proof(state: AgentState) -> str:
    return "settle" if state.get("zk") and not state.get("error") else "escalate"


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)
    for name, fn in [("intake", intake), ("planner", planner), ("mcp_context", mcp_context), ("ml_verify", ml_verify),
                     ("allocate", allocate), ("policy_gate", policy_gate), ("replan", replan), ("human_gate", human_gate),
                     ("zk_prover", zk_prover), ("settle", settle), ("escalate", escalate), ("respond", respond)]:
        g.add_node(name, fn)
    g.add_edge(START, "intake")
    g.add_conditional_edges("intake", route_after_intake, ["planner", "respond"])
    g.add_edge("planner", "mcp_context")
    g.add_edge("mcp_context", "ml_verify")
    g.add_edge("ml_verify", "allocate")
    g.add_edge("allocate", "policy_gate")
    g.add_conditional_edges("policy_gate", route_gate, ["zk_prover", "replan", "human_gate", "escalate", "respond"])
    g.add_edge("replan", "policy_gate")  # cycle
    g.add_conditional_edges("human_gate", route_after_human, ["zk_prover", "escalate"])
    g.add_conditional_edges("zk_prover", route_after_proof, ["settle", "escalate"])
    g.add_edge("settle", "respond")
    g.add_edge("escalate", "respond")
    g.add_edge("respond", END)
    return g.compile(checkpointer=checkpointer)
