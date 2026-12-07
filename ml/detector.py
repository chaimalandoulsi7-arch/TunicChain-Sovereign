"""Water telemetry anomaly detection & 24h forecasting (pure scikit-learn / pandas, no Django).

Three complementary detectors, combined in an ensemble:
1. IsolationForest on engineered multivariate features (value, 2h delta, rolling stats, hour-of-day,
   ambient temperature, pump-window flag) - catches multi-feature context anomalies.
2. Rolling Z-score of the value against its own 6h window - catches abrupt level shifts.
3. Domain rules from spec Table 2 - moisture drop > 12 pts in 2h, or moisture < 33 % under > 35 C,
   night-time pumping (theft), flat-line sensor.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

FEATURES = ["value", "delta_1", "delta_2h", "roll_mean", "roll_std", "z", "hour_sin", "hour_cos", "temp", "pump_window"]
MODEL_DIR = Path(__file__).resolve().parent / "models"

CRIT_MOISTURE = 33.0
SIROCCO_TEMP = 35.0
DROP_2H = 12.0


def build_features(df: pd.DataFrame, temp: pd.Series | None = None, window: str = "6h") -> pd.DataFrame:
    """df: columns [timestamp, value] for ONE node+metric. Returns df with feature columns."""
    d = df.sort_values("timestamp").copy()
    d["timestamp"] = pd.to_datetime(d["timestamp"], utc=True)
    d = d.set_index("timestamp")
    v = d["value"].astype(float)
    d["delta_1"] = v.diff().fillna(0.0)
    d["delta_2h"] = (v - v.rolling("2h").max()).fillna(0.0)  # drop from the 2h peak (<= 0)
    prev = v.shift(1)
    d["roll_mean"] = prev.rolling(window, min_periods=3).mean().fillna(v.iloc[0])
    d["roll_std"] = prev.rolling(window, min_periods=3).std().fillna(0.0)
    d["z"] = ((v - d["roll_mean"]) / d["roll_std"].clip(lower=0.5)).fillna(0.0).clip(-50, 50)
    hours = d.index.hour + d.index.minute / 60.0
    d["hour_sin"] = np.sin(2 * np.pi * hours / 24)
    d["hour_cos"] = np.cos(2 * np.pi * hours / 24)
    d["pump_window"] = (((hours >= 5) & (hours < 7)) | ((hours >= 17) & (hours < 19))).astype(float)
    if temp is not None and len(temp):
        t = temp.copy()
        t.index = pd.to_datetime(t.index, utc=True)
        d["temp"] = t.sort_index().reindex(d.index, method="nearest").astype(float).values
    else:
        d["temp"] = 25.0
    # flat-line detector helper: number of identical consecutive values
    same = (v.diff().abs() < 1e-9).astype(int)
    d["flat_run"] = same.groupby((same == 0).cumsum()).cumsum()
    return d.reset_index()


@dataclass
class Detection:
    timestamp: pd.Timestamp
    value: float
    if_score: float
    z: float
    if_flag: bool
    z_flag: bool
    rule: str | None
    anomaly: bool
    anomaly_type: str
    severity: str  # LOW | MEDIUM | CRITICAL


class WaterAnomalyDetector:
    def __init__(self, metric: str, contamination: float = 0.01, z_threshold: float = 3.5, random_state: int = 42):
        self.metric = metric
        self.z_threshold = z_threshold
        self.strong_if_score = 0.12  # decision_function margin for a stand-alone IF alarm
        self.model = Pipeline(
            [
                ("scale", StandardScaler()),
                ("iforest", IsolationForest(n_estimators=200, contamination=contamination, random_state=random_state)),
            ]
        )
        self.fitted = False

    # ------------------------------------------------------------------ training
    def fit(self, feature_frames: list[pd.DataFrame]) -> "WaterAnomalyDetector":
        X = pd.concat([f[FEATURES] for f in feature_frames], ignore_index=True)
        self.model.fit(X.values)
        self.fitted = True
        return self

    def save(self, path: Path | None = None) -> Path:
        path = path or MODEL_DIR / f"iforest_{self.metric.lower()}.joblib"
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)
        return path

    @classmethod
    def load(cls, metric: str, path: Path | None = None) -> "WaterAnomalyDetector | None":
        path = path or MODEL_DIR / f"iforest_{metric.lower()}.joblib"
        return joblib.load(path) if path.exists() else None

    # ------------------------------------------------------------------ inference
    def _rule(self, row) -> str | None:
        if self.metric == "MOISTURE":
            if row["delta_2h"] <= -DROP_2H:
                return "PIPE_BURST"
            if row["value"] < CRIT_MOISTURE and row["temp"] > SIROCCO_TEMP:
                return "SIROCCO_STRESS"
            if row["flat_run"] >= 9:  # 90 min frozen at 10-min sampling
                return "SENSOR_STUCK"
        if self.metric == "FLOW":
            if row["value"] > 200:
                return "PIPE_BURST"
            if row["pump_window"] == 0 and row["value"] > 30:
                return "WATER_THEFT"
        if self.metric == "TEMP" and row["value"] > 38:
            return "SIROCCO_STRESS"
        return None

    def score(self, feats: pd.DataFrame) -> list[Detection]:
        X = feats[FEATURES].values
        if self.fitted:
            raw = -self.model.decision_function(X)  # > 0 means anomalous
            pred = self.model.predict(X) == -1
        else:
            raw = np.zeros(len(feats))
            pred = np.zeros(len(feats), dtype=bool)
        out = []
        for i, row in enumerate(feats.to_dict("records")):
            z = float(row["z"])
            z_flag = abs(z) >= self.z_threshold
            rule = self._rule(row)
            if_flag = bool(pred[i])
            # ensemble vote: a domain rule fires, OR both statistical detectors agree
            # (z-score is meaningless on the on/off pump FLOW signal, so FLOW relies on IF + rules)
            strong_if = if_flag and raw[i] >= self.strong_if_score
            anomaly = bool(rule) or (if_flag and z_flag and self.metric != "FLOW") or strong_if
            if rule and (rule in {"PIPE_BURST", "WATER_THEFT"} or (if_flag or z_flag)):
                severity = "CRITICAL"
            elif rule or (if_flag and z_flag):
                severity = "MEDIUM"
            else:
                severity = "LOW"
            atype = rule or ("ZSCORE_SHIFT" if z_flag else "ISOLATION_OUTLIER")
            out.append(
                Detection(row["timestamp"], float(row["value"]), round(float(raw[i]), 4), round(z, 3),
                          if_flag, z_flag, rule, anomaly, atype, severity)
            )
        return out


def forecast_deficit_24h(moisture: pd.Series, area_ha: float = 1.0, target_pct: float = 45.0) -> dict:
    """Linear trend on the last 12h of moisture -> projected minimum in 24h and water deficit (m3).

    Rule of thumb for sandy-loam soils of central Tunisia: raising 1 ha by 1 moisture point over a
    30 cm root zone needs ~3 m3 of water.
    """
    s = moisture.dropna().sort_index()
    if len(s) < 4:
        return {"projected_moisture_24h": float(s.iloc[-1]) if len(s) else None, "deficit_m3": 0.0, "slope_per_h": 0.0}
    s = s[s.index >= s.index.max() - pd.Timedelta("12h")]
    hours = (s.index - s.index[0]).total_seconds() / 3600.0
    slope, intercept = np.polyfit(hours, s.values.astype(float), 1)
    projected = float(intercept + slope * (hours[-1] + 24))
    projected = float(np.clip(projected, 0, 100))
    deficit = max(0.0, target_pct - projected) * 3.0 * area_ha
    return {"projected_moisture_24h": round(projected, 2), "deficit_m3": round(deficit, 2), "slope_per_h": round(float(slope), 4)}
