import pytest
from rest_framework.test import APIClient

from core.models import CooperativeUnit, ResourceNodePlot, StakeholderUser


class FakeLedger:
    """Stands in for LedgerClient when no Anvil node is available."""

    calls = []

    def __init__(self, *a, **k):
        self.address = "0x" + "ab" * 20

    def anchor_settlement(self, **kw):
        FakeLedger.calls.append(kw)
        n = len(FakeLedger.calls)
        return {"tx_hash": "0x" + f"{n:064x}", "block_number": n, "gas_used": 1_000_000,
                "contract_address": self.address, "network_name": "fake-chain", "agent_address": self.address}


def chain_available():
    try:
        from web3 import Web3

        return Web3(Web3.HTTPProvider("http://localhost:8545", request_kwargs={"timeout": 2})).is_connected()
    except Exception:
        return False


@pytest.fixture
def fake_ledger(monkeypatch):
    import blockchain.web3_client as wc

    FakeLedger.calls = []
    monkeypatch.setattr(wc, "LedgerClient", FakeLedger)
    return FakeLedger


@pytest.fixture
def world(db, settings):
    settings.AGENT_AUTOSTART_DISABLED = True
    settings.TUNIC = {**settings.TUNIC, "LLM_PROVIDER": "offline", "N8N_WEBHOOK_URL": ""}
    R = StakeholderUser.Role

    def mk(username, role, gov="Kasserine"):
        u = StakeholderUser(username=username, role=role, governorate=gov)
        u.set_password("Tunic2026!")
        u.save()
        return u

    users = {
        "farmer": mk("farmer", R.COOP_MEMBER), "farmer2": mk("farmer2", R.COOP_MEMBER, "Gafsa"),
        "auditor": mk("auditor", R.REGIONAL_AUDITOR), "auditor_gaf": mk("auditor_gaf", R.REGIONAL_AUDITOR, "Gafsa"),
        "admin": mk("admin", R.NATIONAL_ADMIN), "agent": mk("agent", R.AGENT_SERVICE),
    }
    kas = CooperativeUnit.objects.create(name="GDA Foussana", governorate="Kasserine", daily_quota_limit=1200)
    gaf = CooperativeUnit.objects.create(name="GDA Sened", governorate="Gafsa", daily_quota_limit=900)
    n1 = ResourceNodePlot.objects.create(coop=kas, owner=users["farmer"], node_code="KAS-001", crop_or_sector_type="Olive", area_ha=2, allocated_share_pct=10)
    n2 = ResourceNodePlot.objects.create(coop=gaf, owner=users["farmer2"], node_code="GAF-001", crop_or_sector_type="Pistachio", area_ha=3, allocated_share_pct=14)
    return {"users": users, "coops": {"kas": kas, "gaf": gaf}, "nodes": {"kas": n1, "gaf": n2}}


@pytest.fixture
def client_for():
    def make(user):
        c = APIClient()
        r = c.post("/api/auth/login/", {"username": user.username, "password": "Tunic2026!"}, format="json")
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}")
        return c

    return make
