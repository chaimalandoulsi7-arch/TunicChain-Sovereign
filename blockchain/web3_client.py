"""Web3.py client for WaterCoopQuotaRegistry on Foundry Anvil (or Polygon Amoy / Arbitrum Sepolia).

Configuration comes from env (WEB3_PROVIDER_URL, AGENT_PRIVATE_KEY, WEB3_CHAIN_NAME). The deployed
address is cached in blockchain/artifacts/deployment.json (keyed by chain id) and auto-deployed on
first use, so `docker compose up` works on a fresh Anvil.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from web3 import Web3

ART_DIR = Path(__file__).resolve().parent / "artifacts"
ARTIFACT = ART_DIR / "WaterCoopQuotaRegistry.json"
DEPLOYMENT = ART_DIR / "deployment.json"
_lock = threading.Lock()


def _cfg(key, default=""):
    try:
        from django.conf import settings

        return settings.TUNIC.get(key, os.environ.get(key, default))
    except Exception:
        return os.environ.get(key, default)


def _b32(x) -> bytes:
    if isinstance(x, bytes):
        return x
    return bytes.fromhex(str(x).removeprefix("0x"))


class LedgerClient:
    def __init__(self, provider_url: str | None = None, private_key: str | None = None, address: str | None = None):
        self.w3 = Web3(Web3.HTTPProvider(provider_url or _cfg("WEB3_PROVIDER_URL", "http://localhost:8545"), request_kwargs={"timeout": 30}))
        key = private_key or _cfg("AGENT_PRIVATE_KEY")
        if not key:
            raise RuntimeError("AGENT_PRIVATE_KEY not configured")
        self.account = self.w3.eth.account.from_key(key)
        self.network_name = _cfg("WEB3_CHAIN_NAME", "Foundry-Anvil-Local")
        art = json.loads(ARTIFACT.read_text())
        self.abi, self.bytecode = art["abi"], art["bytecode"]
        self.address = address or self._ensure_deployed()
        self.contract = self.w3.eth.contract(address=self.address, abi=self.abi)

    # ------------------------------------------------------------------ deployment
    def _send(self, tx_fn, gas: int | None = None):
        tx = tx_fn.build_transaction(
            {
                "from": self.account.address,
                "nonce": self.w3.eth.get_transaction_count(self.account.address, "pending"),
                "chainId": self.w3.eth.chain_id,
            }
        )
        if gas:
            tx["gas"] = gas
        signed = self.account.sign_transaction(tx)
        tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        return self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60)

    def deploy(self) -> str:
        receipt = self._send(self.w3.eth.contract(abi=self.abi, bytecode=self.bytecode).constructor())
        addr = receipt.contractAddress
        data = json.loads(DEPLOYMENT.read_text()) if DEPLOYMENT.exists() else {}
        data[str(self.w3.eth.chain_id)] = {"address": addr, "tx_hash": receipt.transactionHash.hex(), "block": receipt.blockNumber}
        DEPLOYMENT.write_text(json.dumps(data, indent=1))
        return addr

    def _ensure_deployed(self) -> str:
        with _lock:
            env_addr = _cfg("CONTRACT_ADDRESS", "")
            if env_addr:
                return Web3.to_checksum_address(env_addr)
            data = json.loads(DEPLOYMENT.read_text()) if DEPLOYMENT.exists() else {}
            entry = data.get(str(self.w3.eth.chain_id))
            if entry and self.w3.eth.get_code(entry["address"]) not in (b"", b"\x00"):
                return entry["address"]
            return self.deploy()  # fresh Anvil (state reset) -> redeploy

    # ------------------------------------------------------------------ writes
    def anchor_settlement(self, *, commitment, range_commitment, range_proof, governorate, thread_id, quota_units, bound_units) -> dict:
        fn = self.contract.functions.anchorZKSettlement(
            _b32(commitment), _b32(range_commitment), _b32(range_proof), governorate, thread_id, int(quota_units), int(bound_units)
        )
        gas = int(fn.estimate_gas({"from": self.account.address}) * 1.2)
        r = self._send(fn, gas=gas)
        if r.status != 1:
            raise RuntimeError(f"transaction reverted: {r.transactionHash.hex()}")
        return {
            "tx_hash": "0x" + r.transactionHash.hex().removeprefix("0x"),
            "block_number": r.blockNumber,
            "gas_used": r.gasUsed,
            "contract_address": self.address,
            "network_name": self.network_name,
            "agent_address": self.account.address,
        }

    # ------------------------------------------------------------------ reads
    def get_settlement(self, commitment) -> dict:
        s = self.contract.functions.getSettlement(_b32(commitment)).call()
        keys = ["zkCommitmentHash", "rangeCommitment", "governorate", "agentThreadId", "maxQuotaUnits", "boundUnits", "timestamp", "verifierAgent", "valveOpened"]
        d = dict(zip(keys, s))
        for k in ("zkCommitmentHash", "rangeCommitment"):
            d[k] = "0x" + d[k].hex()
        return d

    def verify_range(self, rc, proof, quota_units, bound_units) -> bool:
        return self.contract.functions.verifyRangeProof(_b32(rc), _b32(proof), int(quota_units), int(bound_units)).call()

    def verify_opening(self, commitment, node_id, alloc_units, quota_units, salt) -> dict:
        c_ok, r_ok, q_ok = self.contract.functions.verifyOpening(
            _b32(commitment), node_id, int(alloc_units), int(quota_units), _b32(salt)
        ).call()
        return {"commitment_ok": c_ok, "range_ok": r_ok, "within_quota": q_ok}

    def settlement_count(self) -> int:
        return self.contract.functions.settlementCount().call()

    def recent_events(self, from_block: int = 0) -> list[dict]:
        logs = self.contract.events.SettlementAnchored().get_logs(from_block=from_block)
        return [
            {"commitment": "0x" + e.args.zkCommitmentHash.hex(), "governorate": e.args.governorate,
             "thread_id": e.args.agentThreadId, "quota_units": e.args.maxQuotaUnits,
             "tx_hash": "0x" + e.transactionHash.hex().removeprefix("0x"), "block": e.blockNumber}
            for e in logs
        ]
