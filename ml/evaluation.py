"""Evaluation harness: Precision / Recall / F1 on labelled synthetic anomalies.

Usage:  python -m ml.evaluation            (writes reports/ml_evaluation.{json,md} and trains ml/models/*)
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score

from simulator.generator import SimulationConfig, random_anomaly_plan, simulate

from .detector import WaterAnomalyDetector, build_features

ROOT = Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "reports"
EVAL_METRICS = ("MOISTURE", "FLOW", "TEMP")


def _frames(rows: list[dict]):
    df = pd.DataFrame(rows)
    out = {}
    for (code, metric), g in df.groupby(["node_code", "metric_type"]):
        out[(code, metric)] = g.sort_values("timestamp").reset_index(drop=True)
    return out


def _features_for(frames, code, metric):
    g = frames[(code, metric)]
    temp = frames[(code, "TEMP")].set_index("timestamp")["value"]
    f = build_features(g[["timestamp", "value"]], temp=temp)
    f["label"] = g["label"].values
    f["anomaly_type_true"] = g["anomaly_type"].values
    return f


def train_detectors(seed: int = 1, n_nodes: int = 6, hours: int = 24 * 7, save: bool = True):
    codes = [f"TRN-{i:03d}" for i in range(n_nodes)]
    rows = simulate(SimulationConfig(node_codes=codes, hours=hours, seed=seed))
    frames = _frames(rows)
    detectors = {}
    for metric in ("MOISTURE", "FLOW", "TEMP", "STOCK"):
        feats = [_features_for(frames, c, metric) for c in codes]
        det = WaterAnomalyDetector(metric).fit(feats)
        if save:
            det.save()
        detectors[metric] = det
    return detectors


def _prf(y, p):
    tn, fp, fn, tp = confusion_matrix(y, p, labels=[0, 1]).ravel()
    return {
        "precision": round(precision_score(y, p, zero_division=0), 4),
        "recall": round(recall_score(y, p, zero_division=0), 4),
        "f1": round(f1_score(y, p, zero_division=0), 4),
        "tp": int(tp), "fp": int(fp), "fn": int(fn), "tn": int(tn),
    }


def evaluate(detectors=None, seed: int = 2, n_nodes: int = 8, hours: int = 24 * 5) -> dict:
    detectors = detectors or train_detectors()
    codes = [f"TST-{i:03d}" for i in range(n_nodes)]
    plan = random_anomaly_plan(codes, hours, seed=seed + 100, per_node=2)
    rows = simulate(SimulationConfig(node_codes=codes, hours=hours, seed=seed, anomalies=plan))
    frames = _frames(rows)

    records = []
    for code in codes:
        for metric in EVAL_METRICS:
            f = _features_for(frames, code, metric)
            dets = detectors[metric].score(f)
            for row, d in zip(f.to_dict("records"), dets):
                records.append({
                    "node": code, "metric": metric, "timestamp": row["timestamp"], "label": int(row["label"]),
                    "true_type": row["anomaly_type_true"], "if": int(d.if_flag), "z": int(d.z_flag),
                    "rule": int(bool(d.rule)), "ensemble": int(d.anomaly), "pred_type": d.anomaly_type,
                })
    r = pd.DataFrame(records)
    methods = {"IsolationForest": "if", "RollingZScore": "z", "DomainRules": "rule", "Ensemble": "ensemble"}
    overall = {name: _prf(r["label"], r[col]) for name, col in methods.items()}
    per_metric = {m: _prf(g["label"], g["ensemble"]) for m, g in r.groupby("metric")}

    # event-level recall: an injected anomaly window counts as detected if any point inside is flagged
    events = []
    for a in plan:
        g = r[(r["node"] == a.node_code) & (r["true_type"] == a.kind)]
        events.append({"node": a.node_code, "kind": a.kind, "start_h": round(a.start_hour, 1),
                       "detected": bool(g["ensemble"].any()),
                       "first_detection_delay_min": None if not g["ensemble"].any() else int(
                           (g[g["ensemble"] == 1]["timestamp"].min() - g["timestamp"].min()).total_seconds() // 60)})
    ev = pd.DataFrame(events)
    per_type = {k: {"events": int(len(g)), "detected": int(g["detected"].sum()),
                    "event_recall": round(float(g["detected"].mean()), 4)} for k, g in ev.groupby("kind")}

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {"nodes": n_nodes, "hours": hours, "step_min": 10, "points": int(len(r)),
                    "anomalous_points": int(r["label"].sum()), "injected_events": len(plan), "seed": seed},
        "point_level": overall,
        "ensemble_per_metric": per_metric,
        "event_level": {"recall": round(float(ev["detected"].mean()), 4), "per_type": per_type, "events": events},
    }
    return report


def write_report(report: dict) -> Path:
    REPORT_DIR.mkdir(exist_ok=True)
    (REPORT_DIR / "ml_evaluation.json").write_text(json.dumps(report, indent=2, default=str))
    lines = [
        "# ML anomaly detection - evaluation report", "",
        f"Generated: {report['generated_at']}  ",
        f"Dataset: {report['dataset']['nodes']} plots x {report['dataset']['hours']} h @10 min, "
        f"{report['dataset']['points']} points, {report['dataset']['anomalous_points']} labelled anomalous, "
        f"{report['dataset']['injected_events']} injected events (seed {report['dataset']['seed']}).", "",
        "## Point-level metrics (MOISTURE + FLOW + TEMP)", "",
        "| Method | Precision | Recall | F1 | TP | FP | FN |", "|---|---|---|---|---|---|---|",
    ]
    for name, m in report["point_level"].items():
        lines.append(f"| {name} | {m['precision']} | {m['recall']} | {m['f1']} | {m['tp']} | {m['fp']} | {m['fn']} |")
    lines += ["", "## Ensemble per metric", "", "| Metric | Precision | Recall | F1 |", "|---|---|---|---|"]
    for name, m in report["ensemble_per_metric"].items():
        lines.append(f"| {name} | {m['precision']} | {m['recall']} | {m['f1']} |")
    lines += ["", f"## Event-level recall: {report['event_level']['recall']}", "",
              "| Anomaly type | Events | Detected | Recall |", "|---|---|---|---|"]
    for k, m in report["event_level"]["per_type"].items():
        lines.append(f"| {k} | {m['events']} | {m['detected']} | {m['event_recall']} |")
    path = REPORT_DIR / "ml_evaluation.md"
    path.write_text("\n".join(lines) + "\n")
    return path


if __name__ == "__main__":
    rep = evaluate(train_detectors())
    print(write_report(rep).read_text())
