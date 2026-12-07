"""LangGraph agent loop + gRPC ingestion (offline LLM, fake or real chain)."""
from datetime import datetime, timedelta, timezone

import grpc
import pytest

from core.models import AgentLoopExecution, AnomalyAndForecastEvent, OnChainZKReceipt, TelemetryReading
from tests.conftest import chain_available

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def fresh_graph(monkeypatch):
    import agent.runner as r
    from langgraph.checkpoint.memory import MemorySaver

    monkeypatch.setattr(r, "_GRAPH", None)
    monkeypatch.setattr(r, "get_checkpointer", lambda: MemorySaver())


def _flow(node, start, hours, lpm):
    """Realistic flow-meter day: pumping only in the GDA windows 05-07h and 17-19h (4 h/day)."""
    rows = []
    for i in range(hours * 6):
        ts = start + timedelta(minutes=10 * i)
        on = 5 <= ts.hour < 7 or 17 <= ts.hour < 19
        rows.append(TelemetryReading(node=node, metric_type="FLOW", value=lpm if on else 0.4, timestamp=ts))
    TelemetryReading.objects.bulk_create(rows)


def _share(node, pct):
    node.allocated_share_pct = pct
    node.save()


def test_darja_request_settles_with_receipt(world, fake_ledger):
    from agent.runner import start_run

    ex = start_run(trigger_source="Darja_SMS", text="n7eb nesgi KAS-001 40 m3", user=world["users"]["farmer"])
    assert ex.status == AgentLoopExecution.Status.SETTLED, ex.final_recommendation
    nodes = [t["node"] for t in ex.reasoning_trace]
    assert nodes == ["intake", "planner", "mcp_context", "ml_verify", "allocate", "policy_gate", "zk_prover", "settle", "respond"]
    assert OnChainZKReceipt.objects.get(agent_execution=ex).tx_hash.startswith("0x")
    assert {c["name"] for c in ex.mcp_tools_invoked} >= {"calculate_evapotranspiration_budget", "check_quota_compliance"}
    assert {"DarjaDialectParserSkill", "ZKWaterComplianceProverSkill"} <= {s["skill"] for s in ex.skills_executed}
    world["nodes"]["kas"].refresh_from_db()
    assert world["nodes"]["kas"].is_valve_or_dispatch_active


def test_self_correction_loop_caps_allocation(world, fake_ledger):
    from agent.runner import start_run

    # quota 3% of 1200 = 36 m3; 115 L/min x 4 h = 27.6 m3 used -> ~8.4 m3 left; farmer asks 20 m3
    _share(world["nodes"]["kas"], 3)
    _flow(world["nodes"]["kas"], datetime(2026, 7, 15, tzinfo=timezone.utc), 24, 115)
    ex = start_run(trigger_source="Darja_SMS", text="n7eb nesgi KAS-001 20 m3", user=world["users"]["farmer"])
    nodes = [t["node"] for t in ex.reasoning_trace]
    assert "replan" in nodes and nodes.count("policy_gate") >= 2
    assert ex.status == AgentLoopExecution.Status.SETTLED
    assert fake_ledger.calls[-1]["quota_units"] == 360


def test_rejects_when_quota_exhausted(world, fake_ledger):
    from agent.runner import start_run

    _share(world["nodes"]["kas"], 2)  # quota 24 m3 < 27.6 m3 already pumped
    _flow(world["nodes"]["kas"], datetime(2026, 7, 15, tzinfo=timezone.utc), 24, 115)
    ex = start_run(trigger_source="Darja_SMS", text="n7eb nesgi KAS-001 10 m3", user=world["users"]["farmer"])
    assert ex.status == AgentLoopExecution.Status.REJECTED
    assert "escalate" in [t["node"] for t in ex.reasoning_trace] and not fake_ledger.calls


def test_human_gate_interrupt_and_resume(world, fake_ledger, settings):
    from agent.runner import resume_run, start_run

    settings.TUNIC = {**settings.TUNIC, "AGENT_REQUIRE_HUMAN_APPROVAL": True}
    ev = AnomalyAndForecastEvent.objects.create(node=world["nodes"]["kas"], anomaly_type="PIPE_BURST", severity="CRITICAL", isolation_forest_score=0.3)
    # telemetry showing the burst so ML verification confirms CRITICAL
    from simulator.generator import figure3_scenario, simulate

    cfg = figure3_scenario()
    cfg.hours = 17
    TelemetryReading.objects.bulk_create([TelemetryReading(node=world["nodes"]["kas"], metric_type=r["metric_type"], value=r["value"],
                                                           timestamp=r["timestamp"]) for r in simulate(cfg)])
    ex = start_run(trigger_source="gRPC_Anomaly", anomaly_event=ev)
    assert ex.status == AgentLoopExecution.Status.AWAITING_APPROVAL
    assert not fake_ledger.calls
    ex = resume_run(ex, approved=True, auditor="auditor")
    assert ex.status == AgentLoopExecution.Status.SETTLED and len(fake_ledger.calls) == 1
    assert "human_gate" in [t["node"] for t in ex.reasoning_trace]


def test_grpc_stream_ingest_detects_and_rejects_bad_signatures(world, settings):
    from grpc_service.generated import tunisovereign_pb2 as pb
    from grpc_service.generated import tunisovereign_pb2_grpc as pb_grpc
    from grpc_service.security import sign
    from grpc_service.server import serve
    from simulator.generator import figure3_scenario, simulate

    secret = settings.TUNIC["TELEMETRY_HMAC_SECRET"]
    server, port = serve(host="127.0.0.1", port=0, block=False)
    try:
        stub = pb_grpc.TelemetryIngestServiceStub(grpc.insecure_channel(f"127.0.0.1:{port}"))
        cfg = figure3_scenario()
        cfg.hours = 18
        rows = simulate(cfg)

        def packets():
            for r in rows:
                ts = r["timestamp"].isoformat()
                yield pb.TelemetryPacket(node_code="KAS-001", metric_type=r["metric_type"], value=r["value"], iso_timestamp=ts,
                                         signature_hmac=sign(secret, "KAS-001", r["metric_type"], r["value"], ts))
            yield pb.TelemetryPacket(node_code="KAS-001", metric_type="FLOW", value=1.0, iso_timestamp=ts, signature_hmac="forged")

        ack = stub.StreamTelemetry(packets())
        assert ack.accepted_count == len(rows) and ack.rejected_count == 1
        assert ack.anomalies_detected >= 1 and ack.anomaly_triggered
        assert TelemetryReading.objects.filter(ingestion_protocol="gRPC").count() == len(rows)
        assert AnomalyAndForecastEvent.objects.filter(severity="CRITICAL", anomaly_type="PIPE_BURST").exists()
        verdict = stub.EvaluateNodeAnomaly(pb.NodeRequest(node_code="KAS-001"))
        assert verdict.node_code == "KAS-001"
        with pytest.raises(grpc.RpcError):
            stub.EvaluateNodeAnomaly(pb.NodeRequest(node_code="NOPE-999"))
    finally:
        server.stop(0)


@pytest.mark.chain
@pytest.mark.skipif(not chain_available(), reason="Anvil not running on localhost:8545")
def test_real_chain_settlement_and_auditor_opening(world):
    from agent.runner import start_run
    from blockchain.web3_client import LedgerClient

    ex = start_run(trigger_source="Darja_SMS", text="n7eb nesgi KAS-001 25 m3", user=world["users"]["farmer"])
    assert ex.status == AgentLoopExecution.Status.SETTLED, ex.final_recommendation
    rc = OnChainZKReceipt.objects.get(agent_execution=ex)
    L = LedgerClient()
    s = L.get_settlement(rc.zk_commitment_hash)
    assert s["agentThreadId"] == ex.thread_id and s["maxQuotaUnits"] == 1200
    op = rc.private_opening_json
    assert L.verify_opening(rc.zk_commitment_hash, op["node_code"], op["alloc_units"], op["quota_units"], op["salt"]) == {
        "commitment_ok": True, "range_ok": True, "within_quota": True}
    assert not L.verify_opening(rc.zk_commitment_hash, op["node_code"], op["alloc_units"] + 1, op["quota_units"], op["salt"])["commitment_ok"]
