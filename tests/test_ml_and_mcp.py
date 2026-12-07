import pytest

from mcp_server.client import MCPToolClient
from ml.evaluation import evaluate, train_detectors


def test_ml_evaluation_metrics_reasonable():
    dets = train_detectors(save=False, n_nodes=3, hours=72)
    rep = evaluate(dets, n_nodes=4, hours=72)
    ens = rep["point_level"]["Ensemble"]
    assert ens["precision"] > 0.6 and ens["recall"] > 0.4
    assert rep["event_level"]["recall"] >= 0.75


def test_mcp_capabilities_and_pure_tools():
    c = MCPToolClient("memory")
    caps = c.list_capabilities()
    assert {"calculate_evapotranspiration_budget", "check_quota_compliance", "get_latest_telemetry"} <= set(caps["tools"])
    assert "water://governorate/{gov_name}/aquifer-quota" in caps["resource_templates"]
    assert c.read_resource("water://governorate/Gafsa/aquifer-quota")["max_l_ha"] == 3800
    r = c.call_tool("calculate_evapotranspiration_budget", {"soil_moisture_pct": 20, "temp_c": 42, "humidity_pct": 15, "max_quota": 30, "area_ha": 3})
    assert r["capped_by_quota"] and r["recommended_allocation"] == 30


@pytest.mark.django_db(transaction=True)
def test_mcp_db_tools(world):
    c = MCPToolClient("memory")
    prof = c.read_resource("water://node/KAS-001/profile")
    assert prof["daily_quota_m3"] == 120.0 and "latitude" not in prof
    qc = c.call_tool("check_quota_compliance", {"node_code": "KAS-001", "requested_m3": 200})
    assert qc["compliant"] is False and qc["remaining_m3"] == 120.0
