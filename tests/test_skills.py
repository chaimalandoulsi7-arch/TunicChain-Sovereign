"""Unit tests for the 3 modular agent skills (no Django DB, no network)."""
from datetime import datetime, timedelta, timezone

import pytest

from simulator.generator import SimulationConfig, figure3_scenario, simulate
from skills import DarjaDialectParserSkill, SoilTelemetryAnomalySkill, ZKWaterComplianceProverSkill
from skills import zk_crypto as zk


# ------------------------------------------------------------------ Skill 1: Darja
@pytest.mark.parametrize(
    "text,intent",
    [
        ("n7eb nesgi el parcelle KAS-001 taw", "REQUEST_IRRIGATION"),
        ("نحب نسقي اليوم 200 لتر", "REQUEST_IRRIGATION"),
        ("el tuyau mkasser w el ma yseyeb fel GAF-002", "REPORT_LEAK"),
        ("قداش باقي في حصتي؟", "CHECK_QUOTA"),
        ("el chhili 9wi w el zitoun yebes", "REPORT_HEAT_STRESS"),
        ("bonjour", "UNKNOWN"),
    ],
)
def test_darja_intents(text, intent):
    res = DarjaDialectParserSkill().execute({"text": text})
    assert res.ok and res.output["intent"] == intent


def test_darja_entities_and_units():
    out = DarjaDialectParserSkill().execute({"text": "Ahla, n7eb nesgi kas-002 30 m3 fissa, ana fi Kasserine"}).output
    assert out["node_code"] == "KAS-002"
    assert out["requested_volume_m3"] == 30.0
    assert out["urgent"] is True and out["governorate"] == "Kasserine"
    litres = DarjaDialectParserSkill().execute({"text": "نحب نسقي ٥٠٠ لتر"}).output
    assert litres["requested_volume_m3"] == pytest.approx(0.5)


def test_darja_llm_refinement_only_when_unsure():
    calls = []

    def llm(text):
        calls.append(text)
        return {"intent": "REPORT_LEAK", "confidence": 0.8}

    skill = DarjaDialectParserSkill(llm_fn=llm)
    assert skill.execute({"text": "n7eb nesgi nesgi"}).output["method"] == "lexicon"
    out = skill.execute({"text": "fama mochkla kbira"}).output
    assert out["intent"] == "REPORT_LEAK" and out["method"] == "lexicon+llm" and len(calls) == 1


def test_darja_errors_are_captured():
    res = DarjaDialectParserSkill().execute({"text": "   "})
    assert not res.ok and "empty" in res.error
    res = DarjaDialectParserSkill().execute({"audio_path": "/tmp/x.ogg"})
    assert not res.ok and "speech-to-text" in res.error


# ------------------------------------------------------------------ Skill 2: telemetry anomaly
def _readings(cfg):
    return [{"timestamp": r["timestamp"], "metric_type": r["metric_type"], "value": r["value"]} for r in simulate(cfg)]


def test_anomaly_skill_detects_figure3_burst():
    cfg = figure3_scenario()
    cfg.hours = 17  # stop in the middle of the 14h-18h burst
    out = SoilTelemetryAnomalySkill().execute({"node_code": "KAS-001", "readings": _readings(cfg), "area_ha": 2}).output
    assert out["is_anomalous"] and out["severity"] == "CRITICAL"
    assert out["anomaly_type"] == "PIPE_BURST"
    assert out["forecast"]["deficit_m3"] >= 0


def test_anomaly_skill_quiet_on_normal_day():
    cfg = SimulationConfig(node_codes=["KAS-009"], hours=20, seed=5)
    cfg.start = datetime(2026, 7, 15, 0, 0, tzinfo=timezone.utc)
    out = SoilTelemetryAnomalySkill().execute({"node_code": "KAS-009", "readings": _readings(cfg), "lookback_points": 6}).output
    assert out["severity"] in {"NONE", "LOW", "MEDIUM"}
    assert out["severity"] != "CRITICAL"


def test_anomaly_skill_validation():
    assert not SoilTelemetryAnomalySkill().execute({"node_code": "X", "readings": []}).ok


# ------------------------------------------------------------------ Skill 3: ZK compliance
def test_zk_commitment_and_range_proof_roundtrip():
    out = ZKWaterComplianceProverSkill().execute(
        {"node_code": "KAS-001", "allocation_m3": 37.4, "quota_m3": 120, "governorate": "Kasserine", "thread_id": "t", "settle": False}
    ).output
    assert out["locally_verified"] and out["alloc_units"] == 374 and out["quota_units"] == 1200
    # privacy: nothing private in the public inputs
    pub = str(out["public_inputs"])
    assert "KAS-001" not in pub and "374" not in pub
    # auditor can open the commitment
    op = out["private_opening"]
    c = zk.opening_commitment(op["node_code"], op["alloc_units"], op["quota_units"], bytes.fromhex(op["salt"][2:]))
    assert zk.hx(c) == out["zk_commitment_hash"]


def test_zk_rejects_quota_breach_and_forgery():
    res = ZKWaterComplianceProverSkill().execute(
        {"node_code": "KAS-001", "allocation_m3": 130, "quota_m3": 120, "governorate": "Kasserine", "thread_id": "t"})
    assert not res.ok and "quota breach" in res.error
    salt = zk.new_salt()
    rc = zk.range_commit(salt, alloc_units=1300, bound=2400)
    # a cheater cannot produce a proof for quota 1200 from a commitment to 1300
    for fake in (zk.range_seed(salt), zk.hash_chain(zk.range_seed(salt), 5)):
        assert not zk.range_verify(rc, fake, quota_units=1200, bound=2400)


def test_zk_settles_through_injected_ledger():
    class L:
        def anchor_settlement(self, **kw):
            self.kw = kw
            return {"tx_hash": "0x01", "block_number": 1}

    ledger = L()
    out = ZKWaterComplianceProverSkill(ledger=ledger).execute(
        {"node_code": "GAF-001", "allocation_m3": 10, "quota_m3": 126, "governorate": "Gafsa", "thread_id": "t9"}).output
    assert out["tx"]["tx_hash"] == "0x01" and ledger.kw["quota_units"] == 1260


def test_skills_describe_schemas():
    for s in (DarjaDialectParserSkill(), SoilTelemetryAnomalySkill(), ZKWaterComplianceProverSkill()):
        d = s.describe()
        assert d["name"] and "properties" in d["input_schema"]
