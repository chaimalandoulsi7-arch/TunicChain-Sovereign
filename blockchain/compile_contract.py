"""Compile contracts/WaterCoopQuotaRegistry.sol -> blockchain/artifacts/WaterCoopQuotaRegistry.json.

Uses py-solc-x. Set SOLC_BINARY to a local solc (e.g. from GitHub releases) or let solcx install 0.8.24.
The compiled artifact is committed, so the runtime never needs a compiler.
"""
import json
import os
from pathlib import Path

import solcx

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "contracts" / "WaterCoopQuotaRegistry.sol"
OUT = Path(__file__).resolve().parent / "artifacts" / "WaterCoopQuotaRegistry.json"
SOLC_VERSION = "0.8.24"


def compile_contract() -> dict:
    solc_bin = os.environ.get("SOLC_BINARY")
    if solc_bin:
        kwargs = {"solc_binary": solc_bin}
    else:
        solcx.install_solc(SOLC_VERSION)
        kwargs = {"solc_version": SOLC_VERSION}
    result = solcx.compile_standard(
        {
            "language": "Solidity",
            "sources": {SRC.name: {"content": SRC.read_text()}},
            "settings": {
                "optimizer": {"enabled": True, "runs": 200},
                "evmVersion": "shanghai",
                "outputSelection": {"*": {"*": ["abi", "evm.bytecode.object"]}},
            },
        },
        **kwargs,
    )
    c = result["contracts"][SRC.name]["WaterCoopQuotaRegistry"]
    artifact = {"contractName": "WaterCoopQuotaRegistry", "abi": c["abi"], "bytecode": "0x" + c["evm"]["bytecode"]["object"]}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(artifact, indent=1))
    return artifact


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    a = compile_contract()
    print(f"compiled -> {OUT} ({len(a['bytecode']) // 2} bytes)")
