"""Privacy layer primitives, byte-for-byte compatible with WaterCoopQuotaRegistry.sol.

1. Opening commitment (spec 4.4):
       C = sha256( abi.encodePacked(string nodeId, uint256 allocUnits, uint256 quotaUnits, bytes32 salt) )
   Hides the plot identity and exact draw; an auditor given (nodeId, alloc, quota, salt) can open it.

2. Hash-chain range proof (HashWires / PayWord style) proving  alloc <= quota  WITHOUT revealing alloc:
       seed  = sha256( abi.encodePacked(salt, "range-seed") )
       RC    = H^(N - alloc)(seed)          range commitment, N = public upper bound (N >= quota)
       proof = H^(quota - alloc)(seed)      only computable if alloc <= quota
       verify:  H^(N - quota)(proof) == RC    (done on-chain by the smart contract)
   Forging a proof for alloc > quota requires inverting SHA-256. The verifier learns only alloc <= quota.
   This is a hash-based zero-knowledge range argument (random-oracle model), not a zk-SNARK; the
   Circom circuit in circuits/ is the SNARK upgrade path.
"""
from __future__ import annotations

import hashlib
import secrets

UNIT_M3 = 0.1  # 1 on-chain unit = 0.1 m3 = 100 litres
MAX_CHAIN = 50_000


def h(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def to_units(m3: float) -> int:
    return int(round(m3 / UNIT_M3))


def new_salt() -> bytes:
    return secrets.token_bytes(32)


def _u256(x: int) -> bytes:
    if x < 0:
        raise ValueError("uint256 cannot be negative")
    return x.to_bytes(32, "big")


def opening_commitment(node_id: str, alloc_units: int, quota_units: int, salt: bytes) -> bytes:
    return h(node_id.encode() + _u256(alloc_units) + _u256(quota_units) + salt)


def range_seed(salt: bytes) -> bytes:
    return h(salt + b"range-seed")


def hash_chain(x: bytes, n: int) -> bytes:
    for _ in range(n):
        x = h(x)
    return x


def choose_bound(quota_units: int) -> int:
    n = max(quota_units * 2, quota_units + 10)
    if n > MAX_CHAIN:
        raise ValueError(f"quota too large for on-chain chain verification ({quota_units} units)")
    return n


def range_commit(salt: bytes, alloc_units: int, bound: int) -> bytes:
    if alloc_units > bound:
        raise ValueError("allocation above public bound")
    return hash_chain(range_seed(salt), bound - alloc_units)


def range_prove(salt: bytes, alloc_units: int, quota_units: int) -> bytes:
    if alloc_units > quota_units:
        raise ValueError("cannot prove: allocation exceeds quota")
    return hash_chain(range_seed(salt), quota_units - alloc_units)


def range_verify(rc: bytes, proof: bytes, quota_units: int, bound: int) -> bool:
    if quota_units > bound:
        return False
    return hash_chain(proof, bound - quota_units) == rc


def hx(b: bytes) -> str:
    return "0x" + b.hex()
