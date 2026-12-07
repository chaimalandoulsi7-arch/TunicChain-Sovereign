"""Realistic, reproducible Tunisian semi-arid telemetry generator (no Django dependency).

Physics (per plot, 10-min step by default):
- TEMP: diurnal sinusoid (min ~05h, max ~15h) + seasonal offset + noise; Sirocco events add +8..12 C.
- FLOW (L/min): pump schedule 05-07h and 17-19h (GDA rotation) ~120 L/min, else ~0.
- MOISTURE (%): bucket model - irrigation input from FLOW, evapotranspiration loss growing with
  temperature, slow drainage toward field capacity; clipped 0..100.
- STOCK (m below ground, piezometer): slow aquifer drawdown while pumping + recovery.

Anomaly injection (labels kept as ground truth for Precision/Recall/F1):
- PIPE_BURST: flow spike +200..300 L/min, moisture collapses > 12 points in 2h.
- WATER_THEFT: unscheduled night pumping (01-03h) with no moisture gain.
- SIROCCO_STRESS: heatwave > 38 C, moisture below 33 %.
- SENSOR_STUCK: moisture frozen at a constant value (hard case).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np

METRICS = ("MOISTURE", "FLOW", "TEMP", "STOCK")
ANOMALY_TYPES = ("PIPE_BURST", "WATER_THEFT", "SIROCCO_STRESS", "SENSOR_STUCK")


@dataclass
class InjectedAnomaly:
    node_code: str
    kind: str
    start_hour: float  # hours since simulation start
    duration_h: float


@dataclass
class SimulationConfig:
    node_codes: list[str]
    start: datetime = field(default_factory=lambda: datetime(2026, 7, 15, tzinfo=timezone.utc))
    hours: int = 72
    step_min: int = 10
    seed: int = 42
    season_offset_c: float = 6.0  # July in interior Tunisia
    anomalies: list[InjectedAnomaly] = field(default_factory=list)


def random_anomaly_plan(node_codes, hours, seed=7, per_node=2, kinds=ANOMALY_TYPES) -> list[InjectedAnomaly]:
    rng = np.random.default_rng(seed)
    plan = []
    for code in node_codes:
        used = []
        for _ in range(per_node):
            kind = str(rng.choice(kinds))
            for _try in range(20):
                if kind == "WATER_THEFT":
                    day = int(rng.integers(1, max(2, hours // 24)))
                    start = day * 24 + 1.0
                else:
                    start = float(rng.uniform(12, hours - 8))
                if all(abs(start - u) > 10 for u in used):
                    break
            used.append(start)
            dur = {"PIPE_BURST": 4.0, "WATER_THEFT": 2.0, "SIROCCO_STRESS": 6.0, "SENSOR_STUCK": 3.0}[kind]
            plan.append(InjectedAnomaly(code, kind, start, dur))
    return plan


def _in_pump_window(hour_of_day: float) -> bool:
    return 5 <= hour_of_day < 7 or 17 <= hour_of_day < 19


def simulate(cfg: SimulationConfig) -> list[dict]:
    """Return a flat list of readings: {node_code, metric_type, timestamp, value, label, anomaly_type}."""
    rng = np.random.default_rng(cfg.seed)
    steps = int(cfg.hours * 60 / cfg.step_min)
    dt_h = cfg.step_min / 60.0
    rows: list[dict] = []
    by_node: dict[str, list[InjectedAnomaly]] = {}
    for a in cfg.anomalies:
        by_node.setdefault(a.node_code, []).append(a)

    for idx, code in enumerate(cfg.node_codes):
        node_rng = np.random.default_rng(cfg.seed * 1000 + idx)
        moisture = 56.0 + node_rng.normal(0, 2)
        stock = 42.0 + node_rng.normal(0, 3)
        stuck_value = None
        base_flow = 115 + node_rng.normal(0, 8)
        for s in range(steps):
            t_h = s * dt_h
            ts = cfg.start + timedelta(minutes=s * cfg.step_min)
            hod = (ts.hour + ts.minute / 60.0)
            active = [a for a in by_node.get(code, []) if a.start_hour <= t_h < a.start_hour + a.duration_h]
            kinds = {a.kind for a in active}
            # recovery phase (spec Fig. 3): after a burst / heatwave the agent re-opens the valve
            # and emergency irrigation brings the plot back above 45 % within a few hours
            recovering = any(
                a.start_hour + a.duration_h <= t_h < a.start_hour + a.duration_h + 6
                and a.kind in {"PIPE_BURST", "SIROCCO_STRESS"}
                for a in by_node.get(code, [])
            )

            temp = 22 + cfg.season_offset_c + 9 * math.sin((hod - 9) / 24 * 2 * math.pi) + rng.normal(0, 0.6)
            if "SIROCCO_STRESS" in kinds:
                temp += 10 + rng.normal(0, 1)

            flow = base_flow + rng.normal(0, 6) if _in_pump_window(hod) else max(0.0, rng.normal(0.4, 0.3))
            if "WATER_THEFT" in kinds:
                flow = 85 + rng.normal(0, 5)
            if "PIPE_BURST" in kinds:
                flow += 240 + rng.normal(0, 20)

            # soil bucket model
            irrigation_gain = 0.0
            if flow > 20 and not ({"WATER_THEFT", "PIPE_BURST"} & kinds):
                irrigation_gain = flow * dt_h * 0.06
            et_loss = max(0.0, temp - 14) * 0.055 * dt_h * (1.8 if "SIROCCO_STRESS" in kinds else 1.0)
            drainage = (moisture - 55.0) * 0.04 * dt_h if moisture > 55 else 0.0
            moisture = moisture + irrigation_gain - et_loss - drainage + rng.normal(0, 0.25)
            if "PIPE_BURST" in kinds:
                moisture -= 7.5 * dt_h + rng.normal(0, 0.3)  # > 12 pts in 2h
            if "SIROCCO_STRESS" in kinds:
                moisture = min(moisture, 32.0 + rng.normal(0, 0.8))
            if recovering and moisture < 50:
                moisture += 9.0 * dt_h
            moisture = float(np.clip(moisture, 3, 98))

            reported_moisture = moisture
            if "SENSOR_STUCK" in kinds:
                stuck_value = stuck_value if stuck_value is not None else round(moisture, 1)
                reported_moisture = stuck_value
            else:
                stuck_value = None

            stock += (0.035 * dt_h if flow > 20 else -0.01 * dt_h) + rng.normal(0, 0.01)

            values = {
                "MOISTURE": round(reported_moisture, 2),
                "FLOW": round(max(0.0, flow), 2),
                "TEMP": round(temp, 2),
                "STOCK": round(stock, 3),
            }
            # which metric carries the ground-truth label for each anomaly kind
            label_metrics = {
                "PIPE_BURST": {"MOISTURE", "FLOW"},
                "WATER_THEFT": {"FLOW"},
                "SIROCCO_STRESS": {"MOISTURE", "TEMP"},
                "SENSOR_STUCK": {"MOISTURE"},
            }
            for metric, value in values.items():
                lbl_kind = next((k for k in kinds if metric in label_metrics[k]), None)
                rows.append(
                    {
                        "node_code": code,
                        "metric_type": metric,
                        "timestamp": ts,
                        "value": value,
                        "label": int(lbl_kind is not None),
                        "anomaly_type": lbl_kind or "",
                    }
                )
    return rows


def figure3_scenario(node_code="KAS-001", seed=42) -> SimulationConfig:
    """Spec Figure 3: a Kasserine plot losing moisture between t=14h and t=18h."""
    return SimulationConfig(
        node_codes=[node_code], hours=24, seed=seed,
        anomalies=[InjectedAnomaly(node_code, "PIPE_BURST", 14.0, 4.0)],
    )
