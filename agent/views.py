import tempfile

from django.shortcuts import get_object_or_404
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import AgentLoopExecution
from core.permissions import IsCoopMember, IsRegionalAuditor, scope_queryset_by_role
from core.serializers import AgentLoopExecutionSerializer

from .runner import resume_run, start_run


class DarjaIntentSerializer(serializers.Serializer):
    text = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    audio = serializers.FileField(required=False)
    channel = serializers.ChoiceField(choices=["SMS", "Voice", "Telegram", "WhatsApp", "Dashboard"], default="SMS")

    def validate(self, attrs):
        if not attrs.get("text") and not attrs.get("audio"):
            raise serializers.ValidationError("Provide `text` or an `audio` file.")
        return attrs


class DarjaIntentView(APIView):
    """POST /api/v1/darja-intent/ (alias /api/v1/voice-intent/): Darja text or voice note -> LangGraph loop."""

    permission_classes = [IsCoopMember]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request):
        ser = DarjaIntentSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        audio_path = None
        if ser.validated_data.get("audio"):
            f = ser.validated_data["audio"]
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix="." + f.name.rsplit(".", 1)[-1])
            for chunk in f.chunks():
                tmp.write(chunk)
            tmp.close()
            audio_path = tmp.name
        trigger = "Darja_Voice" if audio_path else f"Darja_{ser.validated_data['channel']}"
        execution = start_run(trigger_source=trigger, text=ser.validated_data.get("text", ""), audio_path=audio_path, user=request.user)
        code = status.HTTP_201_CREATED if execution.status != AgentLoopExecution.Status.FAILED else status.HTTP_422_UNPROCESSABLE_ENTITY
        return Response(AgentLoopExecutionSerializer(execution).data, status=code)


class AgentExecutionViewSet(viewsets.ReadOnlyModelViewSet):
    """/api/v1/agent-executions/ - loop traces; POST {id}/approve/ resumes an interrupted run."""

    serializer_class = AgentLoopExecutionSerializer
    permission_classes = [IsCoopMember]
    filterset_fields = ["status", "trigger_source", "node__node_code"]
    lookup_field = "thread_id"

    def get_queryset(self):
        qs = AgentLoopExecution.objects.select_related("node", "zk_receipt")
        return scope_queryset_by_role(qs, self.request.user)

    @action(detail=True, methods=["post"], permission_classes=[IsRegionalAuditor])
    def approve(self, request, thread_id=None):
        execution = get_object_or_404(AgentLoopExecution, thread_id=thread_id)
        if execution.status != AgentLoopExecution.Status.AWAITING_APPROVAL:
            return Response({"detail": f"run is {execution.status}, nothing to approve"}, status=status.HTTP_409_CONFLICT)
        approved = bool(request.data.get("approved", True))
        execution = resume_run(execution, approved=approved, auditor=request.user.username)
        return Response(AgentLoopExecutionSerializer(execution).data)


class TriggerAuditView(APIView):
    """POST /api/v1/agent/audit/ {node_code}: scheduled / manual audit run (auditors, admins, agents)."""

    permission_classes = [IsRegionalAuditor]

    def post(self, request):
        from core.models import ResourceNodePlot

        node = get_object_or_404(ResourceNodePlot, node_code=request.data.get("node_code"))
        text = f"audit {node.node_code} 9addech ba9i quota"
        execution = start_run(trigger_source="Scheduled_Audit", text=text, node=node, user=node.owner)
        return Response(AgentLoopExecutionSerializer(execution).data, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([IsCoopMember])
def agent_graph(request):
    """Mermaid source of the compiled StateGraph (shown in the dashboard)."""
    from .graph import build_graph

    g = build_graph().get_graph()
    lines = ['digraph G { rankdir=TB; node [shape=box, style="rounded,filled", fillcolor="#eef4fc", color="#257de0", fontname="Helvetica"];']
    for n in g.nodes:
        if n in ("__start__", "__end__"):
            lines.append(f'"{n}" [shape=circle, label="{n.strip("_")}", fillcolor="#ffffff", color="#666666"];')
    for e in g.edges:
        style = "dashed" if e.conditional else "solid"
        label = f' label="{e.data}"' if e.data else ""
        lines.append(f'"{e.source}" -> "{e.target}" [style={style}{label}];')
    lines.append("}")
    return Response({"mermaid": g.draw_mermaid(), "dot": "\n".join(lines)})
