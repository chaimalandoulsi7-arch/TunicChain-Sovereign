from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Optional as _Optional

DESCRIPTOR: _descriptor.FileDescriptor

class TelemetryPacket(_message.Message):
    __slots__ = ("node_code", "metric_type", "value", "iso_timestamp", "signature_hmac", "is_injected_anomaly")
    NODE_CODE_FIELD_NUMBER: _ClassVar[int]
    METRIC_TYPE_FIELD_NUMBER: _ClassVar[int]
    VALUE_FIELD_NUMBER: _ClassVar[int]
    ISO_TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    SIGNATURE_HMAC_FIELD_NUMBER: _ClassVar[int]
    IS_INJECTED_ANOMALY_FIELD_NUMBER: _ClassVar[int]
    node_code: str
    metric_type: str
    value: float
    iso_timestamp: str
    signature_hmac: str
    is_injected_anomaly: bool
    def __init__(self, node_code: _Optional[str] = ..., metric_type: _Optional[str] = ..., value: _Optional[float] = ..., iso_timestamp: _Optional[str] = ..., signature_hmac: _Optional[str] = ..., is_injected_anomaly: _Optional[bool] = ...) -> None: ...

class IngestAck(_message.Message):
    __slots__ = ("accepted_count", "anomaly_triggered", "agent_thread_id", "rejected_count", "anomalies_detected")
    ACCEPTED_COUNT_FIELD_NUMBER: _ClassVar[int]
    ANOMALY_TRIGGERED_FIELD_NUMBER: _ClassVar[int]
    AGENT_THREAD_ID_FIELD_NUMBER: _ClassVar[int]
    REJECTED_COUNT_FIELD_NUMBER: _ClassVar[int]
    ANOMALIES_DETECTED_FIELD_NUMBER: _ClassVar[int]
    accepted_count: int
    anomaly_triggered: bool
    agent_thread_id: str
    rejected_count: int
    anomalies_detected: int
    def __init__(self, accepted_count: _Optional[int] = ..., anomaly_triggered: _Optional[bool] = ..., agent_thread_id: _Optional[str] = ..., rejected_count: _Optional[int] = ..., anomalies_detected: _Optional[int] = ...) -> None: ...

class AuditRequest(_message.Message):
    __slots__ = ("node_code", "reason")
    NODE_CODE_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    node_code: str
    reason: str
    def __init__(self, node_code: _Optional[str] = ..., reason: _Optional[str] = ...) -> None: ...

class AuditResponse(_message.Message):
    __slots__ = ("status", "tx_hash", "thread_id", "recommendation")
    STATUS_FIELD_NUMBER: _ClassVar[int]
    TX_HASH_FIELD_NUMBER: _ClassVar[int]
    THREAD_ID_FIELD_NUMBER: _ClassVar[int]
    RECOMMENDATION_FIELD_NUMBER: _ClassVar[int]
    status: str
    tx_hash: str
    thread_id: str
    recommendation: str
    def __init__(self, status: _Optional[str] = ..., tx_hash: _Optional[str] = ..., thread_id: _Optional[str] = ..., recommendation: _Optional[str] = ...) -> None: ...

class NodeRequest(_message.Message):
    __slots__ = ("node_code",)
    NODE_CODE_FIELD_NUMBER: _ClassVar[int]
    node_code: str
    def __init__(self, node_code: _Optional[str] = ...) -> None: ...

class AnomalyVerdict(_message.Message):
    __slots__ = ("node_code", "is_anomalous", "anomaly_type", "severity", "isolation_forest_score", "rolling_z_score", "forecasted_deficit_24h")
    NODE_CODE_FIELD_NUMBER: _ClassVar[int]
    IS_ANOMALOUS_FIELD_NUMBER: _ClassVar[int]
    ANOMALY_TYPE_FIELD_NUMBER: _ClassVar[int]
    SEVERITY_FIELD_NUMBER: _ClassVar[int]
    ISOLATION_FOREST_SCORE_FIELD_NUMBER: _ClassVar[int]
    ROLLING_Z_SCORE_FIELD_NUMBER: _ClassVar[int]
    FORECASTED_DEFICIT_24H_FIELD_NUMBER: _ClassVar[int]
    node_code: str
    is_anomalous: bool
    anomaly_type: str
    severity: str
    isolation_forest_score: float
    rolling_z_score: float
    forecasted_deficit_24h: float
    def __init__(self, node_code: _Optional[str] = ..., is_anomalous: _Optional[bool] = ..., anomaly_type: _Optional[str] = ..., severity: _Optional[str] = ..., isolation_forest_score: _Optional[float] = ..., rolling_z_score: _Optional[float] = ..., forecasted_deficit_24h: _Optional[float] = ...) -> None: ...
