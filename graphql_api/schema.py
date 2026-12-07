"""Strawberry GraphQL gateway (/graphql/) with DataLoader-based N+1 prevention.

Example (single round-trip used by the dashboard):
  query { cooperatives(governorate: "Kasserine") { name dailyQuotaLimit
            nodes { nodeCode dailyQuotaM3 latestAnomalies { anomalyType severity isolationForestScore }
                    agentExecutions { threadId status zkReceipt { txHash zkCommitmentHash blockNumber } } } } }
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

import strawberry
from asgiref.sync import sync_to_async
from strawberry.django.views import AsyncGraphQLView
from strawberry.types import Info

from core.models import AgentLoopExecution, CooperativeUnit, OnChainZKReceipt, StakeholderUser

from .loaders import make_loaders


@strawberry.type
class ZKReceiptType:
    zk_commitment_hash: str
    tx_hash: str
    block_number: int
    network_name: str
    contract_address: str
    is_verified_on_chain: bool
    public_inputs: strawberry.scalars.JSON
    created_at: datetime


@strawberry.type
class AgentExecutionType:
    id: strawberry.ID
    thread_id: str
    trigger_source: str
    status: str
    final_recommendation: str
    confidence_score: float
    skills_executed: strawberry.scalars.JSON
    mcp_tools_invoked: strawberry.scalars.JSON
    created_at: datetime

    @strawberry.field
    async def zk_receipt(self, info: Info) -> Optional[ZKReceiptType]:
        r = await info.context["loaders"]["receipt_by_execution"].load(int(self.id))
        return _receipt(r) if r else None


@strawberry.type
class AnomalyType:
    id: strawberry.ID
    anomaly_type: str
    severity: str
    isolation_forest_score: float
    rolling_z_score: float
    forecasted_deficit_24h: float
    detected_at: datetime


@strawberry.type
class TelemetryType:
    timestamp: datetime
    metric_type: str
    value: float
    ingestion_protocol: str


@strawberry.type
class ResourceNodeType:
    id: strawberry.ID
    node_code: str
    crop_or_sector_type: str
    area_ha: float
    allocated_share_pct: float
    daily_quota_m3: float
    is_valve_or_dispatch_active: bool

    @strawberry.field
    async def latest_anomalies(self, info: Info) -> list[AnomalyType]:
        rows = await info.context["loaders"]["anomalies_by_node"].load(int(self.id))
        return [AnomalyType(id=a.id, anomaly_type=a.anomaly_type, severity=a.severity, isolation_forest_score=a.isolation_forest_score,
                            rolling_z_score=a.rolling_z_score, forecasted_deficit_24h=a.forecasted_deficit_24h, detected_at=a.detected_at) for a in rows]

    @strawberry.field
    async def agent_executions(self, info: Info) -> list[AgentExecutionType]:
        rows = await info.context["loaders"]["executions_by_node"].load(int(self.id))
        return [_execution(e) for e in rows]

    @strawberry.field
    async def recent_telemetry(self, info: Info) -> list[TelemetryType]:
        rows = await info.context["loaders"]["readings_by_node"].load(int(self.id))
        return [TelemetryType(timestamp=r.timestamp, metric_type=r.metric_type, value=r.value, ingestion_protocol=r.ingestion_protocol) for r in rows]


@strawberry.type
class CooperativeType:
    id: strawberry.ID
    name: str
    governorate: str
    daily_quota_limit: float
    aquifer_name: str
    contract_address: str

    @strawberry.field
    async def nodes(self, info: Info) -> list[ResourceNodeType]:
        rows = await info.context["loaders"]["nodes_by_coop"].load(uuid.UUID(str(self.id)))
        return [ResourceNodeType(id=n.id, node_code=n.node_code, crop_or_sector_type=n.crop_or_sector_type, area_ha=n.area_ha,
                                 allocated_share_pct=n.allocated_share_pct,
                                 daily_quota_m3=round(self.daily_quota_limit * n.allocated_share_pct / 100.0, 3),
                                 is_valve_or_dispatch_active=n.is_valve_or_dispatch_active) for n in rows]


def _coop(c: CooperativeUnit) -> CooperativeType:
    return CooperativeType(id=str(c.id), name=c.name, governorate=c.governorate, daily_quota_limit=c.daily_quota_limit,
                           aquifer_name=c.aquifer_name, contract_address=c.contract_address)


def _execution(e: AgentLoopExecution) -> AgentExecutionType:
    return AgentExecutionType(id=e.id, thread_id=e.thread_id, trigger_source=e.trigger_source, status=e.status,
                              final_recommendation=e.final_recommendation, confidence_score=e.confidence_score,
                              skills_executed=e.skills_executed, mcp_tools_invoked=e.mcp_tools_invoked, created_at=e.created_at)


def _receipt(r: OnChainZKReceipt) -> ZKReceiptType:
    return ZKReceiptType(zk_commitment_hash=r.zk_commitment_hash, tx_hash=r.tx_hash, block_number=r.block_number,
                         network_name=r.network_name, contract_address=r.contract_address,
                         is_verified_on_chain=r.is_verified_on_chain, public_inputs=r.public_inputs_json, created_at=r.created_at)


async def _require_user(info: Info) -> StakeholderUser:
    request = info.context["request"]
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise PermissionError("JWT required: Authorization: Bearer <access>")
    from rest_framework_simplejwt.authentication import JWTAuthentication

    ja = JWTAuthentication()
    return await sync_to_async(ja.get_user)(ja.get_validated_token(auth.removeprefix("Bearer ").strip()))


@strawberry.type
class Query:
    @strawberry.field(description="GDA cooperatives, optionally filtered by governorate")
    async def cooperatives(self, info: Info, governorate: Optional[str] = None) -> list[CooperativeType]:
        user = await _require_user(info)

        @sync_to_async
        def fetch():
            qs = CooperativeUnit.objects.all()
            if user.role == StakeholderUser.Role.REGIONAL_AUDITOR:
                qs = qs.filter(governorate=user.governorate)
            if governorate:
                qs = qs.filter(governorate=governorate)
            return list(qs)

        return [_coop(c) for c in await fetch()]

    @strawberry.field(description="Look up an on-chain receipt by its ZK commitment")
    async def zk_receipt(self, info: Info, commitment: str) -> Optional[ZKReceiptType]:
        await _require_user(info)
        r = await sync_to_async(lambda: OnChainZKReceipt.objects.filter(zk_commitment_hash=commitment).first())()
        return _receipt(r) if r else None


@strawberry.type
class Mutation:
    @strawberry.mutation(description="Submit a Darja SMS to the agent loop (same as POST /api/v1/darja-intent/)")
    async def submit_darja_intent(self, info: Info, text: str) -> AgentExecutionType:
        user = await _require_user(info)
        from agent.runner import start_run

        ex = await sync_to_async(start_run, thread_sensitive=False)(trigger_source="Darja_GraphQL", text=text, user=user)
        return _execution(ex)


class TunicGraphQLView(AsyncGraphQLView):
    async def get_context(self, request, response):
        return {"request": request, "response": response, "loaders": make_loaders()}


schema = strawberry.Schema(query=Query, mutation=Mutation)
