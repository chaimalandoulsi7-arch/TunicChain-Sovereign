"""gRPC TelemetryIngestService running inside the Django process space (ORM, signals, ML, agent)."""
from __future__ import annotations

import logging
from concurrent import futures
from datetime import datetime

import grpc
from django.conf import settings
from django.db import close_old_connections, connection, transaction

from core.models import OnChainZKReceipt, ResourceNodePlot, TelemetryReading
from core.signals import telemetry_batch_ingested

from .generated import tunisovereign_pb2 as pb
from .generated import tunisovereign_pb2_grpc as pb_grpc
from .security import verify

log = logging.getLogger("grpc")
VALID_METRICS = {c for c, _ in TelemetryReading.MetricType.choices}
FLUSH_EVERY = 200  # readings per DB flush / ML pass


class TelemetryIngestServicer(pb_grpc.TelemetryIngestServiceServicer):
    def __init__(self):
        self.secret = settings.TUNIC["TELEMETRY_HMAC_SECRET"]
        self._nodes: dict[str, int] = {}

    def _node_id(self, code: str) -> int | None:
        if code not in self._nodes:
            nid = ResourceNodePlot.objects.filter(node_code=code).values_list("id", flat=True).first()
            if nid is None:
                return None
            self._nodes[code] = nid
        return self._nodes[code]

    def _flush(self, buffer: list[TelemetryReading], stats: dict):
        if not buffer:
            return
        with transaction.atomic():
            objs = TelemetryReading.objects.bulk_create(buffer)
        # bulk_create on Postgres returns PKs; reload with node for receivers
        objs = list(TelemetryReading.objects.select_related("node__coop").filter(pk__in=[o.pk for o in objs]))
        responses = telemetry_batch_ingested.send(sender=self.__class__, readings=objs, protocol="gRPC")
        stats["accepted"] += len(objs)
        for _, resp in responses:
            if isinstance(resp, list):  # ML receiver returns created anomaly events
                stats["anomalies"] += len(resp)
                for ev in resp:
                    if ev.severity == "CRITICAL":
                        stats["triggered"] = True
        buffer.clear()

    # ---------------------------------------------------------------- client streaming
    def StreamTelemetry(self, request_iterator, context):
        close_old_connections()
        stats = {"accepted": 0, "rejected": 0, "anomalies": 0, "triggered": False}
        buffer: list[TelemetryReading] = []
        for p in request_iterator:
            node_id = self._node_id(p.node_code)
            ok = (
                node_id is not None and p.metric_type in VALID_METRICS
                and verify(self.secret, p.signature_hmac, p.node_code, p.metric_type, p.value, p.iso_timestamp)
            )
            if not ok:
                stats["rejected"] += 1
                continue
            buffer.append(TelemetryReading(
                node_id=node_id, metric_type=p.metric_type, value=p.value,
                timestamp=datetime.fromisoformat(p.iso_timestamp), ingestion_protocol="gRPC",
                is_injected_anomaly=p.is_injected_anomaly,
            ))
            if len(buffer) >= FLUSH_EVERY:
                self._flush(buffer, stats)
        self._flush(buffer, stats)

        thread_id = ""
        if stats["triggered"]:
            from core.models import AgentLoopExecution

            last = AgentLoopExecution.objects.filter(trigger_source="gRPC_Anomaly").order_by("-created_at").first()
            thread_id = last.thread_id if last else ""
        log.info("StreamTelemetry: %s", stats)
        connection.close()  # gRPC worker thread
        return pb.IngestAck(
            accepted_count=stats["accepted"], rejected_count=stats["rejected"], anomaly_triggered=stats["triggered"],
            anomalies_detected=stats["anomalies"], agent_thread_id=thread_id,
        )

    # ---------------------------------------------------------------- unary
    def TriggerUrgentAudit(self, request, context):
        close_old_connections()
        from agent.runner import start_run

        node = ResourceNodePlot.objects.filter(node_code=request.node_code).first()
        if node is None:
            context.abort(grpc.StatusCode.NOT_FOUND, f"unknown node {request.node_code}")
        ex = start_run(trigger_source="gRPC_Audit", text=f"{request.node_code} {request.reason} 9addech ba9i", node=node, user=node.owner)
        receipt = OnChainZKReceipt.objects.filter(agent_execution=ex).first()
        tx = receipt.tx_hash if receipt else ""
        return pb.AuditResponse(status=ex.status, tx_hash=tx or "", thread_id=ex.thread_id, recommendation=ex.final_recommendation[:500])

    def EvaluateNodeAnomaly(self, request, context):
        close_old_connections()
        from datetime import timedelta

        from skills import SoilTelemetryAnomalySkill

        node = ResourceNodePlot.objects.filter(node_code=request.node_code).first()
        if node is None:
            context.abort(grpc.StatusCode.NOT_FOUND, f"unknown node {request.node_code}")
        last = TelemetryReading.objects.filter(node=node).order_by("-timestamp").first()
        if last is None:
            return pb.AnomalyVerdict(node_code=request.node_code, severity="NONE")
        rows = list(TelemetryReading.objects.filter(node=node, timestamp__gte=last.timestamp - timedelta(hours=12))
                    .values("timestamp", "metric_type", "value"))
        res = SoilTelemetryAnomalySkill().execute({"node_code": node.node_code, "readings": rows, "area_ha": node.area_ha})
        o = res.output if res.ok else {}
        return pb.AnomalyVerdict(
            node_code=node.node_code, is_anomalous=o.get("is_anomalous", False), anomaly_type=o.get("anomaly_type") or "",
            severity=o.get("severity", "NONE"), isolation_forest_score=o.get("isolation_forest_score", 0.0),
            rolling_z_score=o.get("rolling_z_score", 0.0),
            forecasted_deficit_24h=(o.get("forecast") or {}).get("deficit_m3", 0.0),
        )


def serve(host: str | None = None, port: int | None = None, block: bool = True):
    host = host if host is not None else settings.TUNIC["GRPC_HOST"]
    port = port if port is not None else settings.TUNIC["GRPC_PORT"]
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=8), options=[("grpc.max_receive_message_length", 16 * 1024 * 1024)])
    pb_grpc.add_TelemetryIngestServiceServicer_to_server(TelemetryIngestServicer(), server)
    bound = server.add_insecure_port(f"{host}:{port}")
    server.start()
    log.info("gRPC TelemetryIngestService listening on %s:%s", host, bound)
    if block:
        server.wait_for_termination()
    return server, bound
