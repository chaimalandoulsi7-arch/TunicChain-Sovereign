from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import AgentExecutionViewSet, DarjaIntentView, TriggerAuditView, agent_graph

router = DefaultRouter()
router.register("agent-executions", AgentExecutionViewSet, basename="agent-execution")

urlpatterns = [
    path("darja-intent/", DarjaIntentView.as_view(), name="darja-intent"),
    path("voice-intent/", DarjaIntentView.as_view(), name="voice-intent"),
    path("agent/audit/", TriggerAuditView.as_view(), name="agent-audit"),
    path("agent/graph/", agent_graph, name="agent-graph"),
] + router.urls
