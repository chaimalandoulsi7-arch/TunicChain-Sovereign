"""Domain signal bus.

- telemetry_batch_ingested: sent by gRPC / REST ingestion; ml.receivers runs the detector.
- anomaly_detected: sent by ML; agent.receivers may launch the LangGraph loop,
  integrations.receivers pushes a webhook to n8n, streaming broadcasts it.
- receipt_anchored: sent after an on-chain settlement.
"""
from django.dispatch import Signal

telemetry_batch_ingested = Signal()  # kwargs: readings(list[TelemetryReading]), protocol(str)
anomaly_detected = Signal()  # kwargs: event(AnomalyAndForecastEvent)
receipt_anchored = Signal()  # kwargs: receipt(OnChainZKReceipt)
