"""TuniWaterMCP - custom Model Context Protocol server (official Python SDK, FastMCP).

Exposes Track-1 domain context to the LangGraph agent (or any MCP client such as Claude Desktop
or the MCP Inspector) over JSON-RPC 2.0:

Resources
  water://governorate/{gov_name}/aquifer-quota     regional quota policy (static, from GDA rules)
  water://node/{node_code}/profile                  plot profile + daily quota (DB)
  water://node/{node_code}/telemetry-history        last 24h readings (DB)
  water://governorate/{gov_name}/weather            latest Open-Meteo ET0 bulletin pushed by n8n (DB)
Tools
  calculate_evapotranspiration_budget(...)          deterministic allocation under semi-arid stress
  check_quota_compliance(node_code, requested_m3)   today's usage + request vs plot quota (DB)
  get_latest_telemetry(node_code)                   most recent value per metric (DB)
Prompts
  darja_farmer_reply / auditor_escalation

Run:  python -m mcp_server.tuniwater_mcp                (stdio)
      python -m mcp_server.tuniwater_mcp --http 8765    (streamable HTTP, e.g. for MCP Inspector)
"""
from __future__ import annotations

import os
import sys
from datetime import timedelta
from pathlib import Path

from asgiref.sync import sync_to_async
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

mcp = FastMCP(
    "TuniWaterMCP",
    instructions="Water quota, telemetry and evapotranspiration context for Tunisian GDA cooperatives (Track 1).",
    log_level="WARNING",
)

QUOTA_POLICIES = {
    "Kasserine": {"max_l_ha": 4200, "crit_moisture": 35.0, "tier": "Priority-A", "aquifer": "Nappe de Foussana"},
    "Sidi_Bouzid": {"max_l_ha": 4500, "crit_moisture": 33.0, "tier": "Priority-A", "aquifer": "Nappe de Sidi Bouzid"},
    "Gafsa": {"max_l_ha": 3800, "crit_moisture": 36.0, "tier": "Priority-A", "aquifer": "Nappe de Gafsa Nord"},
    "Kairouan": {"max_l_ha": 4000, "crit_moisture": 35.0, "tier": "Priority-B", "aquifer": "Nappe de Kairouan"},
}
DEFAULT_POLICY = {"max_l_ha": 4000, "crit_moisture": 35.0, "tier": "Standard", "aquifer": "unknown"}


def _django():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    from django.apps import apps

    if not apps.ready:
        django.setup()


def _db(fn):
    """Run a sync ORM function from FastMCP's event loop (Django forbids sync ORM in async context)."""

    async def wrapper(*args, **kwargs):
        def call():
            _django()
            from django.db import connection

            try:
                return fn(*args, **kwargs)
            finally:
                connection.close()  # worker thread: never leak a DB connection

        return await sync_to_async(call, thread_sensitive=False)()

    return wrapper


# ====================================================================== Resources
@mcp.resource("water://governorate/{gov_name}/aquifer-quota")
def get_aquifer_quota_policy(gov_name: str) -> dict:
    """Official regional water quota rules (litres / ha / day, critical moisture, priority tier)."""
    return {"governorate": gov_name, **QUOTA_POLICIES.get(gov_name, DEFAULT_POLICY)}


@mcp.resource("water://node/{node_code}/profile")
async def get_node_profile(node_code: str) -> dict:
    """Plot profile: cooperative, crop, area and daily quota in m3 (no GPS - privacy)."""

    def q():
        from core.models import ResourceNodePlot

        n = ResourceNodePlot.objects.select_related("coop").get(node_code=node_code)
        return {
            "node_code": n.node_code, "coop": n.coop.name, "governorate": n.coop.governorate,
            "crop": n.crop_or_sector_type, "area_ha": n.area_ha, "allocated_share_pct": n.allocated_share_pct,
            "daily_quota_m3": n.daily_quota_m3, "valve_open": n.is_valve_or_dispatch_active,
        }

    return await _db(q)()


@mcp.resource("water://node/{node_code}/telemetry-history")
async def get_telemetry_history(node_code: str) -> dict:
    """Last 24h of readings for a plot (all metrics), oldest first."""

    def q():
        from core.models import TelemetryReading

        last = TelemetryReading.objects.filter(node__node_code=node_code).order_by("-timestamp").first()
        if not last:
            return {"node_code": node_code, "readings": []}
        rows = (
            TelemetryReading.objects.filter(node__node_code=node_code, timestamp__gte=last.timestamp - timedelta(hours=24))
            .order_by("timestamp")
            .values("timestamp", "metric_type", "value")
        )
        return {"node_code": node_code, "readings": [{**r, "timestamp": r["timestamp"].isoformat()} for r in rows]}

    return await _db(q)()


@mcp.resource("water://governorate/{gov_name}/weather")
async def get_weather(gov_name: str) -> dict:
    """Latest FAO ET0 / Sirocco bulletin pushed by the n8n 06:00 Open-Meteo workflow."""

    def q():
        from core.models import WeatherBulletin

        w = WeatherBulletin.objects.filter(governorate=gov_name).order_by("-date").first()
        if not w:
            return {"governorate": gov_name, "available": False}
        return {"governorate": gov_name, "available": True, "date": w.date.isoformat(), "et0_mm": w.et0_mm,
                "temp_max_c": w.temp_max_c, "humidity_pct": w.humidity_pct, "sirocco_alert": w.sirocco_alert}

    return await _db(q)()


# ====================================================================== Tools
@mcp.tool()
def calculate_evapotranspiration_budget(
    soil_moisture_pct: float, temp_c: float, humidity_pct: float, max_quota: float, area_ha: float = 1.0, et0_mm: float | None = None
) -> dict:
    """Deterministic allocation (m3) under semi-arid stress, capped by the plot quota (spec Listing 3).

    deficit = (55 - moisture)*65 + max(0, T-28)*45  [L/ha]  x humidity factor x area, optional ET0 term.
    """
    deficit_l = max(0.0, (55.0 - soil_moisture_pct) * 65.0 + max(0.0, temp_c - 28.0) * 45.0)
    if et0_mm is not None:
        deficit_l += max(0.0, et0_mm - 5.0) * 100.0  # 1 mm over 1 ha above baseline ~ 10 m3 -> scaled
    hum_factor = 1.0 + (60.0 - min(60.0, humidity_pct)) / 200.0
    raw_m3 = round(deficit_l * hum_factor * area_ha / 1000.0 * 10.0, 2)  # 10 h irrigation day
    recommended = min(max_quota, raw_m3)
    return {
        "raw_need_m3": raw_m3,
        "recommended_allocation": round(recommended, 2),
        "max_allowed_quota": max_quota,
        "within_quota": raw_m3 <= max_quota,
        "capped_by_quota": raw_m3 > max_quota,
        "utilization_ratio": round(recommended / max(1.0, max_quota), 4),
    }


@mcp.tool()
async def check_quota_compliance(node_code: str, requested_m3: float) -> dict:
    """Today's consumption (integrated flow-meter readings) + request versus the plot's daily quota."""

    def q():
        from django.utils import timezone

        from core.models import ResourceNodePlot, TelemetryReading

        n = ResourceNodePlot.objects.select_related("coop").get(node_code=node_code)
        last = TelemetryReading.objects.filter(node=n).order_by("-timestamp").first()
        ref = last.timestamp if last else timezone.now()
        day = list(
            TelemetryReading.objects.filter(node=n, metric_type="FLOW", timestamp__gt=ref - timedelta(hours=24), timestamp__lte=ref)
            .order_by("timestamp").values_list("timestamp", "value")
        )
        # integrate the flow-meter signal (L/min) over time -> m3 consumed in the last 24h
        used_l = 0.0
        for (t0, v0), (t1, _v1) in zip(day, day[1:]):
            used_l += v0 * min((t1 - t0).total_seconds() / 60.0, 30.0)
        if day:
            used_l += day[-1][1] * 10.0  # last sample covers one sampling period
        used_m3 = round(used_l / 1000.0, 2)
        quota = n.daily_quota_m3
        remaining = round(max(0.0, quota - used_m3), 2)
        return {
            "node_code": node_code, "daily_quota_m3": quota, "used_last_24h_m3": used_m3,
            "requested_m3": requested_m3, "remaining_m3": remaining, "compliant": requested_m3 <= remaining,
            "max_grantable_m3": remaining,
        }

    return await _db(q)()


@mcp.tool()
async def get_latest_telemetry(node_code: str) -> dict:
    """Most recent value of each metric for a plot."""

    def q():
        from core.models import TelemetryReading

        out = {}
        for m in ["MOISTURE", "FLOW", "TEMP", "STOCK"]:
            r = TelemetryReading.objects.filter(node__node_code=node_code, metric_type=m).order_by("-timestamp").first()
            if r:
                out[m] = {"value": r.value, "timestamp": r.timestamp.isoformat()}
        return {"node_code": node_code, "latest": out}

    return await _db(q)()


# ====================================================================== Prompts
@mcp.prompt()
def darja_farmer_reply(intent: str, decision: str, allocation_m3: str, tx_hash: str = "") -> str:
    """Prompt template: confirm a decision to a farmer in Tunisian Darja (short SMS)."""
    return (
        "Inti mosa3ed GDA. Ekteb SMS qsir b'derja tounsia lel fallah.\n"
        f"Niya: {intent}\nQarar: {decision}\nKammiyet el ma: {allocation_m3} m3\n"
        f"Reçu blockchain: {tx_hash or 'mafamech'}\nMa tektebch akthar men 3 jomal."
    )


@mcp.prompt()
def auditor_escalation(node_code: str, anomaly_type: str, severity: str, details: str) -> str:
    """Prompt template: formal French escalation note for the Regional GDA Auditor."""
    return (
        "Rédige une note d'escalade formelle (français, 5 lignes max) pour l'auditeur régional du GDA.\n"
        f"Parcelle: {node_code}\nAnomalie: {anomaly_type} ({severity})\nDétails: {details}"
    )


if __name__ == "__main__":
    if "--http" in sys.argv:
        port = int(sys.argv[sys.argv.index("--http") + 1])
        mcp.settings.host, mcp.settings.port = "0.0.0.0", port
        mcp.run(transport="streamable-http")
    else:
        mcp.run()
