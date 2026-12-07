"""Field telemetry simulator -> Django over gRPC (client-streaming) or REST.

Examples
  python -m simulator.telemetry_simulator --scenario figure3            # spec Fig. 3, KAS-001 burst at 14h-18h
  python -m simulator.telemetry_simulator --scenario random --hours 48  # all seeded plots, random anomalies
  python -m simulator.telemetry_simulator --scenario normal --protocol rest --token <JWT>
  python -m simulator.telemetry_simulator --scenario figure3 --realtime 0.05   # replay with 50 ms between steps
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from itertools import groupby
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from grpc_service.security import sign  # noqa: E402
from simulator.generator import SimulationConfig, figure3_scenario, random_anomaly_plan, simulate  # noqa: E402

DEFAULT_NODES = ["KAS-001", "KAS-002", "KAS-003", "SBZ-001", "SBZ-002", "GAF-001", "GAF-002", "KRN-001"]


def build_rows(args):
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(hours=args.hours)
    start = start.replace(minute=(start.minute // 10) * 10)
    if args.scenario == "figure3":
        cfg = figure3_scenario(args.node or "KAS-001", seed=args.seed)
        cfg.start, cfg.hours = start, args.hours  # burst injected 14h-18h after start
    else:
        nodes = args.nodes.split(",") if args.nodes else DEFAULT_NODES
        plan = random_anomaly_plan(nodes, args.hours, seed=args.seed + 1) if args.scenario == "random" else []
        cfg = SimulationConfig(node_codes=nodes, hours=args.hours, seed=args.seed, start=start, anomalies=plan)
    rows = simulate(cfg)
    rows.sort(key=lambda r: r["timestamp"])
    return rows


def run_grpc(rows, args):
    import grpc

    from grpc_service.generated import tunisovereign_pb2 as pb
    from grpc_service.generated import tunisovereign_pb2_grpc as pb_grpc

    secret = os.environ.get("TELEMETRY_HMAC_SECRET", "tunicchain-sensor-shared-secret")
    target = args.target or os.environ.get("GRPC_TARGET", "localhost:50051")
    stub = pb_grpc.TelemetryIngestServiceStub(grpc.insecure_channel(target))

    def packets(batch):
        for r in batch:
            ts = r["timestamp"].isoformat()
            yield pb.TelemetryPacket(
                node_code=r["node_code"], metric_type=r["metric_type"], value=r["value"], iso_timestamp=ts,
                signature_hmac=sign(secret, r["node_code"], r["metric_type"], r["value"], ts),
                is_injected_anomaly=bool(r["label"]),
            )

    # one stream per simulated hour (realistic gateway upload cadence) -> live dashboard updates
    total = {"accepted": 0, "rejected": 0, "anomalies": 0}
    for hour, batch in groupby(rows, key=lambda r: r["timestamp"].replace(minute=0)):
        batch = list(batch)
        ack = stub.StreamTelemetry(packets(batch))
        total["accepted"] += ack.accepted_count
        total["rejected"] += ack.rejected_count
        total["anomalies"] += ack.anomalies_detected
        flag = f"  ANOMALY -> agent {ack.agent_thread_id}" if ack.anomaly_triggered else ""
        print(f"[gRPC] {hour:%Y-%m-%d %H:%M} sent={len(batch)} accepted={ack.accepted_count} anomalies={ack.anomalies_detected}{flag}")
        if args.realtime:
            time.sleep(args.realtime)
    print(f"done: {total}")


def run_rest(rows, args):
    import requests

    base = args.api or os.environ.get("API_BASE_URL", "http://localhost:8000")
    headers = {"Authorization": f"Bearer {args.token}"}
    for hour, batch in groupby(rows, key=lambda r: r["timestamp"].replace(minute=0)):
        payload = [{"node_code": r["node_code"], "metric_type": r["metric_type"], "value": r["value"],
                    "timestamp": r["timestamp"].isoformat(), "is_injected_anomaly": bool(r["label"])} for r in batch]
        resp = requests.post(f"{base}/api/v1/telemetry/", json=payload, headers=headers, timeout=60)
        print(f"[REST] {hour:%Y-%m-%d %H:%M} -> {resp.status_code}")
        if args.realtime:
            time.sleep(args.realtime)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=["figure3", "random", "normal"], default="figure3")
    ap.add_argument("--protocol", choices=["grpc", "rest"], default="grpc")
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--node", default=None)
    ap.add_argument("--nodes", default=None, help="comma-separated node codes")
    ap.add_argument("--target", default=None, help="gRPC host:port")
    ap.add_argument("--api", default=None)
    ap.add_argument("--token", default=None, help="JWT for REST mode")
    ap.add_argument("--realtime", type=float, default=0.0, help="sleep seconds between hourly batches")
    args = ap.parse_args()
    rows = build_rows(args)
    print(f"simulated {len(rows)} readings ({sum(r['label'] for r in rows)} labelled anomalous)")
    (run_grpc if args.protocol == "grpc" else run_rest)(rows, args)


if __name__ == "__main__":
    main()
