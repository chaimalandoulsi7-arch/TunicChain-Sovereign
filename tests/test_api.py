"""REST + JWT + RBAC + GraphQL (DataLoader) tests."""
import jwt
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import AgentLoopExecution, AnomalyAndForecastEvent, OnChainZKReceipt, ResourceNodePlot, StakeholderUser

pytestmark = pytest.mark.django_db


def test_register_login_refresh_and_custom_claims(client):
    r = client.post("/api/auth/register/", {"username": "fellah1", "password": "Zitouna#2026", "governorate": "Gafsa",
                                            "wallet_address": "0x" + "1" * 40}, content_type="application/json")
    assert r.status_code == 201
    claims = jwt.decode(r.json()["access"], options={"verify_signature": False})
    assert claims["role"] == "COOP_MEMBER" and claims["governorate"] == "Gafsa" and claims["wallet_address"] == "0x" + "1" * 40
    r = client.post("/api/auth/login/", {"username": "fellah1", "password": "Zitouna#2026"}, content_type="application/json")
    assert r.status_code == 200 and r.json()["user"]["role"] == "COOP_MEMBER"
    r2 = client.post("/api/auth/refresh/", {"refresh": r.json()["refresh"]}, content_type="application/json")
    assert r2.status_code == 200 and "access" in r2.json()


def test_cannot_self_register_privileged_role(client):
    r = client.post("/api/auth/register/", {"username": "x", "password": "Zitouna#2026", "role": "NATIONAL_ADMIN"}, content_type="application/json")
    assert r.status_code == 400


def test_rbac_cooperatives(world, client_for):
    farmer, admin = world["users"]["farmer"], world["users"]["admin"]
    payload = {"name": "GDA New", "governorate": "Kairouan", "daily_quota_limit": 500}
    assert client_for(farmer).post("/api/v1/cooperatives/", payload, format="json").status_code == 403
    assert client_for(admin).post("/api/v1/cooperatives/", payload, format="json").status_code == 201
    assert client_for(farmer).get("/api/v1/cooperatives/?governorate=Kairouan").data["count"] == 1


def test_row_level_scoping(world, client_for):
    for key in ("kas", "gaf"):
        AnomalyAndForecastEvent.objects.create(node=world["nodes"][key], anomaly_type="PIPE_BURST", severity="CRITICAL", isolation_forest_score=0.2)
    assert client_for(world["users"]["farmer"]).get("/api/v1/anomalies/").data["count"] == 1
    assert client_for(world["users"]["auditor_gaf"]).get("/api/v1/anomalies/").data["results"][0]["node_code"] == "GAF-001"
    assert client_for(world["users"]["admin"]).get("/api/v1/anomalies/").data["count"] == 2


def test_rest_telemetry_validation_and_ingestion(world, client_for, settings):
    c = client_for(world["users"]["farmer"])
    bad = c.post("/api/v1/telemetry/", {"node_code": "KAS-001", "metric_type": "MOISTURE", "value": 140, "timestamp": "2026-07-15T10:00:00Z"}, format="json")
    assert bad.status_code == 400
    rows = [{"node_code": "KAS-001", "metric_type": "MOISTURE", "value": 50 + i % 3, "timestamp": f"2026-07-15T10:{i:02d}:00Z"} for i in range(10)]
    ok = c.post("/api/v1/telemetry/", rows, format="json")
    assert ok.status_code == 201 and len(ok.data) == 10
    assert c.get("/api/v1/telemetry/?node_code=KAS-001&metric_type=MOISTURE").data["count"] == 10
    assert c.get("/api/v1/telemetry/").data["results"][0]["ingestion_protocol"] == "REST"


def test_unauthenticated_is_401(client):
    assert client.get("/api/v1/telemetry/").status_code == 401


def test_external_weather_with_n8n_token(world, client, settings):
    settings.TUNIC = {**settings.TUNIC, "N8N_INBOUND_TOKEN": "tok"}
    body = {"governorate": "Gafsa", "date": "2026-07-15", "et0_mm": 7.9, "temp_max_c": 41, "humidity_pct": 18, "sirocco_alert": True}
    assert client.post("/api/v1/external-weather/", body, content_type="application/json").status_code in (401, 403)
    r = client.post("/api/v1/external-weather/", body, content_type="application/json", HTTP_X_TUNIC_TOKEN="tok")
    assert r.status_code == 201
    r = client.post("/api/v1/external-weather/", {**body, "et0_mm": 8.1}, content_type="application/json", HTTP_X_TUNIC_TOKEN="tok")
    assert r.status_code == 201  # upsert, same day


GQL = """{ cooperatives { name nodes { nodeCode latestAnomalies { anomalyType }
          agentExecutions { threadId zkReceipt { txHash } } } } }"""


def _seed_graph(world, extra_nodes):
    farmer = world["users"]["farmer"]
    for i in range(extra_nodes):
        n = ResourceNodePlot.objects.create(coop=world["coops"]["kas"], owner=farmer, node_code=f"KAS-1{i:02d}", crop_or_sector_type="x")
        for _ in range(3):
            AnomalyAndForecastEvent.objects.create(node=n, anomaly_type="PIPE_BURST", severity="CRITICAL", isolation_forest_score=0.1)
        ex = AgentLoopExecution.objects.create(thread_id=f"t{i}", trigger_source="test", node=n)
        OnChainZKReceipt.objects.create(agent_execution=ex, zk_commitment_hash=f"0x{i:064x}", tx_hash=f"0x{i + 999:064x}", block_number=i)


@pytest.mark.django_db(transaction=True)
def test_graphql_nested_query_has_constant_query_count(world, client_for):
    c = client_for(world["users"]["admin"])
    _seed_graph(world, 2)
    with CaptureQueriesContext(connection) as small:
        r = c.post("/graphql/", {"query": GQL}, format="json")
    assert r.status_code == 200 and "errors" not in r.json(), r.content
    _seed_graph.__defaults__ = None
    for i in range(10, 20):
        ResourceNodePlot.objects.create(coop=world["coops"]["gaf"], owner=world["users"]["farmer2"], node_code=f"GAF-1{i}", crop_or_sector_type="x")
    with CaptureQueriesContext(connection) as big:
        r = c.post("/graphql/", {"query": GQL}, format="json")
    data = r.json()["data"]["cooperatives"]
    assert sum(len(co["nodes"]) for co in data) == 14
    assert any(n["agentExecutions"] and n["agentExecutions"][0]["zkReceipt"] for co in data for n in co["nodes"])
    # DataLoader: query count does not grow with the number of nodes (no N+1)
    assert len(big.captured_queries) == len(small.captured_queries)


def test_graphql_requires_jwt(client):
    r = client.post("/graphql/", {"query": "{ cooperatives { name } }"}, content_type="application/json")
    assert r.json()["errors"]
