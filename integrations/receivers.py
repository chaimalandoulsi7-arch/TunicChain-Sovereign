from django.dispatch import receiver

from core.signals import anomaly_detected, receipt_anchored

from .n8n import emit


@receiver(anomaly_detected)
def critical_anomaly_to_n8n(sender, event, **kwargs):
    if event.severity == "CRITICAL":
        emit("anomaly.critical", {
            "node_code": event.node.node_code, "governorate": event.node.coop.governorate,
            "owner_phone_hint": event.node.owner.username, "anomaly_type": event.anomaly_type,
            "score": event.isolation_forest_score, "detected_at": event.detected_at,
        })


@receiver(receipt_anchored)
def receipt_to_n8n(sender, receipt, **kwargs):
    ex = receipt.agent_execution
    emit("receipt.anchored", {
        "thread_id": ex.thread_id, "governorate": receipt.public_inputs_json.get("governorate"),
        "tx_hash": receipt.tx_hash, "block": receipt.block_number, "commitment": receipt.zk_commitment_hash,
        "darja_message": ex.final_recommendation.split("Darja SMS:")[-1].strip() if "Darja SMS:" in ex.final_recommendation else "",
        "farmer": ex.node.owner.username if ex.node else None,
    })
