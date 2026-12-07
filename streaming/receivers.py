from django.dispatch import receiver

from core.signals import anomaly_detected, receipt_anchored, telemetry_batch_ingested

from .broadcast import publish


@receiver(telemetry_batch_ingested)
def broadcast_telemetry(sender, readings, protocol, **kwargs):
    publish(
        "telemetry",
        "telemetry.batch",
        {
            "protocol": protocol,
            "count": len(readings),
            "readings": [
                {"node_code": r.node.node_code, "metric": r.metric_type, "value": r.value, "ts": r.timestamp}
                for r in readings[-50:]
            ],
        },
    )


@receiver(anomaly_detected)
def broadcast_anomaly(sender, event, **kwargs):
    publish(
        "anomalies",
        "anomaly.detected",
        {"id": event.id, "node_code": event.node.node_code, "governorate": event.node.coop.governorate,
         "type": event.anomaly_type, "severity": event.severity, "score": event.isolation_forest_score},
    )


@receiver(receipt_anchored)
def broadcast_receipt(sender, receipt, **kwargs):
    publish(
        "receipts",
        "receipt.anchored",
        {"commitment": receipt.zk_commitment_hash, "tx_hash": receipt.tx_hash, "block": receipt.block_number,
         "thread_id": receipt.agent_execution.thread_id},
    )
