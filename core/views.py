from django.db.models import Count, Max, Q
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .filters import AnomalyFilter, TelemetryFilter
from .models import (
    GOVERNORATE_COORDS,
    AnomalyAndForecastEvent,
    CooperativeUnit,
    OnChainZKReceipt,
    ResourceNodePlot,
    TelemetryReading,
)
from .permissions import IsCoopMember, IsRegionalAuditor, ReadAnyWriteAdmin, TelemetryWritePermission, scope_queryset_by_role
from .serializers import (
    AnomalySerializer,
    CooperativeUnitSerializer,
    ResourceNodePlotSerializer,
    TelemetryReadingSerializer,
    ZKReceiptSerializer,
)
from .signals import telemetry_batch_ingested


class CooperativeViewSet(viewsets.ModelViewSet):
    """/api/v1/cooperatives/ - GDA cooperatives (write: NATIONAL_ADMIN)."""

    serializer_class = CooperativeUnitSerializer
    permission_classes = [ReadAnyWriteAdmin]
    filterset_fields = ["governorate"]
    search_fields = ["name", "aquifer_name"]
    ordering_fields = ["name", "daily_quota_limit", "created_at"]

    def get_queryset(self):
        return CooperativeUnit.objects.annotate(node_count=Count("nodes"))

    @action(detail=False, methods=["get"], url_path="governorate-summary")
    def governorate_summary(self, request):
        """Aggregates for the dashboard geo-map."""
        rows = []
        for gov, (lat, lon) in GOVERNORATE_COORDS.items():
            nodes = ResourceNodePlot.objects.filter(coop__governorate=gov)
            agg = AnomalyAndForecastEvent.objects.filter(node__coop__governorate=gov).aggregate(
                total=Count("id"), critical=Count("id", filter=Q(severity="CRITICAL")), last=Max("detected_at")
            )
            rows.append(
                {
                    "governorate": gov, "lat": lat, "lon": lon,
                    "coops": CooperativeUnit.objects.filter(governorate=gov).count(),
                    "nodes": nodes.count(),
                    "active_valves": nodes.filter(is_valve_or_dispatch_active=True).count(),
                    "anomalies": agg["total"], "critical": agg["critical"], "last_anomaly": agg["last"],
                    "receipts": OnChainZKReceipt.objects.filter(agent_execution__node__coop__governorate=gov).count(),
                }
            )
        return Response(rows)


class ResourceNodeViewSet(viewsets.ModelViewSet):
    serializer_class = ResourceNodePlotSerializer
    permission_classes = [ReadAnyWriteAdmin]
    filterset_fields = ["coop", "coop__governorate", "is_valve_or_dispatch_active"]
    search_fields = ["node_code", "crop_or_sector_type"]

    def get_queryset(self):
        qs = ResourceNodePlot.objects.select_related("coop", "owner")
        return scope_queryset_by_role(qs, self.request.user, node_path="")


class TelemetryViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """/api/v1/telemetry/ - list (filterable) or push readings over REST (single or bulk list)."""

    serializer_class = TelemetryReadingSerializer
    permission_classes = [TelemetryWritePermission]
    filterset_class = TelemetryFilter
    ordering_fields = ["timestamp", "value"]

    def get_queryset(self):
        qs = TelemetryReading.objects.select_related("node")
        return scope_queryset_by_role(qs, self.request.user)

    def create(self, request, *args, **kwargs):
        many = isinstance(request.data, list)
        ser = self.get_serializer(data=request.data, many=many)
        ser.is_valid(raise_exception=True)
        objs = ser.save()
        readings = objs if many else [objs]
        telemetry_batch_ingested.send(sender=self.__class__, readings=readings, protocol="REST")
        return Response(ser.data, status=status.HTTP_201_CREATED)


class AnomalyViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AnomalySerializer
    permission_classes = [IsCoopMember]
    filterset_class = AnomalyFilter
    ordering_fields = ["detected_at", "isolation_forest_score"]

    def get_queryset(self):
        qs = AnomalyAndForecastEvent.objects.select_related("node", "node__coop")
        return scope_queryset_by_role(qs, self.request.user)


class ZKReceiptViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ZKReceiptSerializer
    permission_classes = [IsCoopMember]
    filterset_fields = ["network_name", "is_verified_on_chain"]
    lookup_field = "zk_commitment_hash"

    def get_queryset(self):
        qs = OnChainZKReceipt.objects.select_related("agent_execution", "agent_execution__node")
        return scope_queryset_by_role(qs, self.request.user, node_path="agent_execution__node")

    @action(detail=True, methods=["get"])
    def verify(self, request, zk_commitment_hash=None):
        """Re-reads the settlement from the smart contract (independent on-chain check)."""
        from blockchain.web3_client import LedgerClient

        receipt = self.get_object()
        try:
            onchain = LedgerClient().get_settlement(receipt.zk_commitment_hash)
        except Exception as exc:  # chain offline
            return Response({"verified": False, "error": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"verified": onchain["timestamp"] > 0, "on_chain": onchain, "tx_hash": receipt.tx_hash})

    @action(detail=True, methods=["get"], url_path="audit-opening", permission_classes=[IsRegionalAuditor])
    def audit_opening(self, request, zk_commitment_hash=None):
        """Regional auditor only: reveal the off-chain witness and let the CONTRACT check it opens the commitment."""
        from blockchain.web3_client import LedgerClient

        receipt = self.get_object()
        op = receipt.private_opening_json
        try:
            res = LedgerClient().verify_opening(receipt.zk_commitment_hash, op["node_code"], op["alloc_units"], op["quota_units"], op["salt"])
        except Exception as exc:
            return Response({"error": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"opening": op, "on_chain_check": res})
