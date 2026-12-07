"""Django integration of the detector: score freshly ingested readings and persist anomaly events."""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import timedelta

import pandas as pd

from core.models import AnomalyAndForecastEvent, ResourceNodePlot, TelemetryReading
from core.signals import anomaly_detected

from .detector import WaterAnomalyDetector, build_features, forecast_deficit_24h

log = logging.getLogger(__name__)
SCORED_METRICS = ("MOISTURE", "FLOW", "TEMP")
_DETECTORS: dict[str, WaterAnomalyDetector] = {}
SEV_RANK = {"LOW": 1, "MEDIUM": 2, "CRITICAL": 3}


def get_detector(metric: str) -> WaterAnomalyDetector:
    if metric not in _DETECTORS:
        det = WaterAnomalyDetector.load(metric)
        if det is None:
            log.warning("No trained model for %s - training on simulator data (python -m ml.evaluation)", metric)
            from .evaluation import train_detectors

            _DETECTORS.update(train_detectors())
            det = _DETECTORS[metric]
        _DETECTORS[metric] = det
    return _DETECTORS[metric]


def _frame(node, since, metric):
    qs = TelemetryReading.objects.filter(node=node, metric_type=metric, timestamp__gte=since).order_by("timestamp")
    return pd.DataFrame(list(qs.values("id", "timestamp", "value")))


def process_readings(readings: list[TelemetryReading]) -> list[AnomalyAndForecastEvent]:
    """Score every (node, metric) touched by the batch; create at most one event per node+type / 30 min."""
    touched: dict[int, set[str]] = defaultdict(set)
    batch_ids = set()
    for r in readings:
        touched[r.node_id].add(r.metric_type)
        batch_ids.add(r.id)

    created = []
    for node_id, metrics in touched.items():
        node = ResourceNodePlot.objects.select_related("coop").get(pk=node_id)
        newest = max(r.timestamp for r in readings if r.node_id == node_id)
        since = newest - timedelta(hours=12)
        temp_df = _frame(node, since, "TEMP")
        temp = temp_df.set_index("timestamp")["value"] if len(temp_df) else None
        best: dict[str, tuple] = {}
        for metric in metrics & set(SCORED_METRICS):
            df = _frame(node, since, metric)
            if len(df) < 4:
                continue
            feats = build_features(df[["timestamp", "value"]], temp=temp)
            feats["id"] = df["id"].values
            for row, det in zip(feats.to_dict("records"), get_detector(metric).score(feats)):
                if row["id"] not in batch_ids or not det.anomaly:
                    continue
                key = det.anomaly_type
                cur = best.get(key)
                if cur is None or (SEV_RANK[det.severity], det.if_score) > (SEV_RANK[cur[0].severity], cur[0].if_score):
                    best[key] = (det, row["id"], metric)

        if not best:
            continue
        moist = _frame(node, newest - timedelta(hours=12), "MOISTURE")
        fc = forecast_deficit_24h(moist.set_index("timestamp")["value"], area_ha=node.area_ha) if len(moist) else {}
        for atype, (det, reading_id, metric) in best.items():
            recent = AnomalyAndForecastEvent.objects.filter(
                node=node, anomaly_type=atype, reading__timestamp__gte=newest - timedelta(minutes=30)
            ).exists()
            if recent:
                continue
            ev = AnomalyAndForecastEvent.objects.create(
                node=node, reading_id=reading_id, anomaly_type=atype, severity=det.severity,
                isolation_forest_score=det.if_score, rolling_z_score=det.z,
                forecasted_deficit_24h=fc.get("deficit_m3", 0.0),
                details={"metric": metric, "value": det.value, "reading_ts": pd.Timestamp(det.timestamp).isoformat(),
                         "if_flag": det.if_flag, "z_flag": det.z_flag, "rule": det.rule, "forecast": fc},
            )
            created.append(ev)
    for ev in created:
        anomaly_detected.send(sender=AnomalyAndForecastEvent, event=ev)
    return created
