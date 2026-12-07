"""Skill 3 - ZKWaterComplianceProverSkill (a.k.a. ZKContractSettlementSkill).

Builds the privacy-preserving proof that a plot's water draw stays within its ecological quota
(w_i <= Q_max) and, when a ledger client is injected, anchors it on WaterCoopQuotaRegistry.sol.
Only commitments, the quota, the governorate and the agent thread id go on-chain; the plot id,
GPS coordinates, crop yield and exact allocation stay off-chain.
"""
from __future__ import annotations

from typing import Any, Optional, Protocol

from pydantic import BaseModel, Field

from . import zk_crypto as zk
from .base import BaseAgentSkill


class LedgerLike(Protocol):
    def anchor_settlement(self, **kwargs) -> dict: ...


class ZKInput(BaseModel):
    node_code: str
    allocation_m3: float = Field(ge=0)
    quota_m3: float = Field(gt=0)
    governorate: str
    thread_id: str
    settle: bool = True
    salt_hex: Optional[str] = Field(default=None, description="for deterministic tests only")


class ZKOutput(BaseModel):
    zk_commitment_hash: str
    range_commitment: str
    range_proof: str
    alloc_units: int
    quota_units: int
    bound_units: int
    locally_verified: bool
    public_inputs: dict[str, Any]
    private_opening: dict[str, Any]
    tx: Optional[dict[str, Any]] = None


class ZKWaterComplianceProverSkill(BaseAgentSkill[ZKInput, ZKOutput]):
    name = "ZKWaterComplianceProverSkill"
    description = "Salted SHA-256 commitment + hash-chain range proof (w <= Qmax) and on-chain anchoring via Web3.py."
    InputModel = ZKInput
    OutputModel = ZKOutput

    def __init__(self, ledger: LedgerLike | None = None):
        self.ledger = ledger

    def run(self, data: ZKInput) -> ZKOutput:
        alloc_u, quota_u = zk.to_units(data.allocation_m3), zk.to_units(data.quota_m3)
        if alloc_u > quota_u:
            raise ValueError(f"quota breach: {data.allocation_m3} m3 > {data.quota_m3} m3 - re-plan required")
        salt = bytes.fromhex(data.salt_hex.removeprefix("0x")) if data.salt_hex else zk.new_salt()
        bound = zk.choose_bound(quota_u)
        commitment = zk.opening_commitment(data.node_code, alloc_u, quota_u, salt)
        rc = zk.range_commit(salt, alloc_u, bound)
        proof = zk.range_prove(salt, alloc_u, quota_u)
        ok = zk.range_verify(rc, proof, quota_u, bound)

        public = {
            "governorate": data.governorate, "agent_thread_id": data.thread_id, "quota_units": quota_u,
            "bound_units": bound, "unit_m3": zk.UNIT_M3, "range_commitment": zk.hx(rc), "range_proof": zk.hx(proof),
        }
        out = ZKOutput(
            zk_commitment_hash=zk.hx(commitment), range_commitment=zk.hx(rc), range_proof=zk.hx(proof),
            alloc_units=alloc_u, quota_units=quota_u, bound_units=bound, locally_verified=ok,
            public_inputs=public,
            private_opening={"node_code": data.node_code, "alloc_units": alloc_u, "quota_units": quota_u, "salt": zk.hx(salt)},
        )
        if data.settle and self.ledger is not None:
            out.tx = self.ledger.anchor_settlement(
                commitment=commitment, range_commitment=rc, range_proof=proof, governorate=data.governorate,
                thread_id=data.thread_id, quota_units=quota_u, bound_units=bound,
            )
        return out
