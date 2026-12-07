from django.core.management.base import BaseCommand

from blockchain.web3_client import LedgerClient
from core.models import CooperativeUnit


class Command(BaseCommand):
    help = "Deploy (or reuse) WaterCoopQuotaRegistry on the configured EVM and store its address on every cooperative."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="always deploy a fresh contract")

    def handle(self, *args, **opts):
        client = LedgerClient()
        addr = client.deploy() if opts["force"] else client.address
        CooperativeUnit.objects.update(contract_address=addr)
        self.stdout.write(self.style.SUCCESS(
            f"WaterCoopQuotaRegistry at {addr} on chain {client.w3.eth.chain_id} ({client.network_name}); "
            f"{client.settlement_count()} settlements anchored."))
