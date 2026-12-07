import hashlib
import hmac


def packet_message(node_code: str, metric_type: str, value: float, iso_ts: str) -> bytes:
    return f"{node_code}|{metric_type}|{value:.4f}|{iso_ts}".encode()


def sign(secret: str, node_code: str, metric_type: str, value: float, iso_ts: str) -> str:
    return hmac.new(secret.encode(), packet_message(node_code, metric_type, value, iso_ts), hashlib.sha256).hexdigest()


def verify(secret: str, signature: str, node_code: str, metric_type: str, value: float, iso_ts: str) -> bool:
    return hmac.compare_digest(sign(secret, node_code, metric_type, value, iso_ts), signature or "")
