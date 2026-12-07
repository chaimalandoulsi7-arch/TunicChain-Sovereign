from rest_framework.routers import DefaultRouter

from .views import AnomalyViewSet, CooperativeViewSet, ResourceNodeViewSet, TelemetryViewSet, ZKReceiptViewSet

router = DefaultRouter()
router.register("cooperatives", CooperativeViewSet, basename="cooperative")
router.register("nodes", ResourceNodeViewSet, basename="node")
router.register("telemetry", TelemetryViewSet, basename="telemetry")
router.register("anomalies", AnomalyViewSet, basename="anomaly")
router.register("zk-receipts", ZKReceiptViewSet, basename="zk-receipt")

urlpatterns = router.urls
