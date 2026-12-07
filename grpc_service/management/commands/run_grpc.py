from django.core.management.base import BaseCommand

from grpc_service.server import serve


class Command(BaseCommand):
    help = "Start the gRPC TelemetryIngestService (proto3, client-streaming + unary RPCs)."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=None)

    def handle(self, *args, **opts):
        self.stdout.write(self.style.SUCCESS("Starting gRPC server..."))
        serve(port=opts["port"])
