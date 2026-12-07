"""Modular Agent Skills (spec 4.3): reusable, unit-tested Python classes invoked by LangGraph nodes."""
from .base import BaseAgentSkill, SkillResult
from .darja_parser import DarjaDialectParserSkill
from .telemetry_anomaly import SoilTelemetryAnomalySkill
from .zk_compliance import ZKWaterComplianceProverSkill

TelemetryAnomalySkill = SoilTelemetryAnomalySkill  # alias used in spec figure 2
ZKContractSettlementSkill = ZKWaterComplianceProverSkill  # alias used in spec figure 2

__all__ = [
    "BaseAgentSkill",
    "SkillResult",
    "DarjaDialectParserSkill",
    "SoilTelemetryAnomalySkill",
    "ZKWaterComplianceProverSkill",
    "TelemetryAnomalySkill",
    "ZKContractSettlementSkill",
]
