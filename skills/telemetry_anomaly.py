"""Skill 2 - SoilTelemetryAnomalySkill (a.k.a. TelemetryAnomalySkill).

Verifies a suspected leak / water-stress event on one plot: runs the IsolationForest + rolling
Z-score + Table-2 rules ensemble over the recent window and forecasts the 24h water deficit.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

import pandas as pd
from pydantic import BaseModel, Field

from ml.detector import WaterAnomalyDetector, build_features, forecast_deficit_24h

from .base import BaseAgentSkill


class Reading(BaseModel):
    timestamp: datetime
    metric_type: Literal["MOISTURE", "FLOW", "TEMP", "STOCK"]
    value: float


class TelemetryInput(BaseModel):
    node_code: str
    readings: list[Reading] = Field(min_length=1)
    area_ha: float = 1.0
    lookback_points: int = Field(default=12, description="How many most recent points to judge")


class MetricVerdict(BaseModel):
    metric: str
    anomalies: int
    worst_type: Optional[str] = None
    worst_severity: Optional[str] = None
    max_if_score: float = 0.0
    max_abs_z: float = 0.0
    last_value: Optional[float] = None


class TelemetryOutput(BaseModel):
    node_code: str
    is_anomalous: bool
    anomaly_type: Optional[str]
    severity: Literal["NONE", "LOW", "MEDIUM", "CRITICAL"]
    isolation_forest_score: float
    rolling_z_score: float
    per_metric: list[MetricVerdict]
    forecast: dict
    latest: dict[str, float]


SEV_RANK = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "CRITICAL": 3}


class SoilTelemetryAnomalySkill(BaseAgentSkill[TelemetryInput, TelemetryOutput]):
    name = "SoilTelemetryAnomalySkill"
    description = "IsolationForest + rolling Z-score + Table-2 rules leak/stress verification and 24h deficit forecast."
    InputModel = TelemetryInput
    OutputModel = TelemetryOutput

    def __init__(self, detectors: dict[str, WaterAnomalyDetector] | None = None):
        self._detectors = detectors or {}

    def _detector(self, metric: str) -> WaterAnomalyDetector:
        if metric not in self._detectors:
            self._detectors[metric] = WaterAnomalyDetector.load(metric) or WaterAnomalyDetector(metric)
        return self._detectors[metric]

    def run(self, data: TelemetryInput) -> TelemetryOutput:
        df = pd.DataFrame([r.model_dump() for r in data.readings])
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        temp = df[df.metric_type == "TEMP"].set_index("timestamp")["value"].sort_index()
        verdicts, best = [], ("NONE", None, 0.0, 0.0)
        latest = {}
        for metric, g in df.groupby("metric_type"):
            g = g.sort_values("timestamp")
            latest[metric] = float(g["value"].iloc[-1])
            feats = build_features(g[["timestamp", "value"]], temp=temp if len(temp) else None)
            dets = self._detector(metric).score(feats)[-data.lookback_points:]
            flagged = [d for d in dets if d.anomaly]
            worst = max(flagged, key=lambda d: (SEV_RANK[d.severity], d.if_score), default=None)
            verdicts.append(
                MetricVerdict(
                    metric=metric, anomalies=len(flagged),
                    worst_type=worst.anomaly_type if worst else None,
                    worst_severity=worst.severity if worst else None,
                    max_if_score=max((d.if_score for d in dets), default=0.0),
                    max_abs_z=max((abs(d.z) for d in dets), default=0.0),
                    last_value=latest[metric],
                )
            )
            if worst and SEV_RANK[worst.severity] > SEV_RANK[best[0]]:
                best = (worst.severity, worst.anomaly_type, worst.if_score, worst.z)

        moist = df[df.metric_type == "MOISTURE"].set_index("timestamp")["value"]
        forecast = forecast_deficit_24h(moist, area_ha=data.area_ha) if len(moist) else {}
        return TelemetryOutput(
            node_code=data.node_code, is_anomalous=best[0] != "NONE", anomaly_type=best[1], severity=best[0],
            isolation_forest_score=round(best[2], 4), rolling_z_score=round(best[3], 3),
            per_metric=verdicts, forecast=forecast, latest=latest,
        )
