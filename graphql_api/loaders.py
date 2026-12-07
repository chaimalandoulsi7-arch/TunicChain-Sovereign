"""DataLoaders: batch the nested relations of the dashboard query into one SQL query per level.

  cooperatives -> nodes(N) -> latestAnomalies(10 each) -> agentExecutions -> zkReceipt
Without loaders this is 1 + C + N + N + E queries (N+1 problem); with loaders it is 5 queries total.
"""
from collections import defaultdict

from asgiref.sync import sync_to_async
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from strawberry.dataloader import DataLoader

from core.models import AgentLoopExecution, AnomalyAndForecastEvent, OnChainZKReceipt, ResourceNodePlot, TelemetryReading


def _group(rows, key):
    out = defaultdict(list)
    for r in rows:
        out[getattr(r, key)].append(r)
    return out


@sync_to_async
def _nodes_by_coop(keys):
    g = _group(ResourceNodePlot.objects.filter(coop_id__in=keys).order_by("node_code"), "coop_id")
    return [g.get(k, []) for k in keys]


@sync_to_async
def _latest_anomalies(keys, limit=10):
    qs = (
        AnomalyAndForecastEvent.objects.filter(node_id__in=keys)
        .annotate(rn=Window(RowNumber(), partition_by=[F("node_id")], order_by=F("detected_at").desc()))
        .filter(rn__lte=limit)
    )
    g = _group(qs, "node_id")
    return [g.get(k, []) for k in keys]


@sync_to_async
def _executions_by_node(keys, limit=5):
    qs = (
        AgentLoopExecution.objects.filter(node_id__in=keys)
        .annotate(rn=Window(RowNumber(), partition_by=[F("node_id")], order_by=F("created_at").desc()))
        .filter(rn__lte=limit)
    )
    g = _group(qs, "node_id")
    return [g.get(k, []) for k in keys]


@sync_to_async
def _receipt_by_execution(keys):
    m = {r.agent_execution_id: r for r in OnChainZKReceipt.objects.filter(agent_execution_id__in=keys)}
    return [m.get(k) for k in keys]


@sync_to_async
def _latest_readings(keys, limit=24):
    qs = (
        TelemetryReading.objects.filter(node_id__in=keys)
        .annotate(rn=Window(RowNumber(), partition_by=[F("node_id")], order_by=F("timestamp").desc()))
        .filter(rn__lte=limit)
    )
    g = _group(qs, "node_id")
    return [g.get(k, []) for k in keys]


def make_loaders():
    return {
        "nodes_by_coop": DataLoader(load_fn=_nodes_by_coop),
        "anomalies_by_node": DataLoader(load_fn=_latest_anomalies),
        "executions_by_node": DataLoader(load_fn=_executions_by_node),
        "receipt_by_execution": DataLoader(load_fn=_receipt_by_execution),
        "readings_by_node": DataLoader(load_fn=_latest_readings),
    }
