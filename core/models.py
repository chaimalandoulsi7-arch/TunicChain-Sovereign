"""TunicChain-Sovereign domain model (Track 1: water & agricultural co-ops).

Follows Listing 1 of the DS2 spec, with a few additions needed by Track 1:
- WeatherBulletin (n8n -> /api/v1/external-weather/, Open-Meteo ET0)
- AgentLoopExecution.node / status / trace (to link agent runs to plots)
"""
import uuid

from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Governorate(models.TextChoices):
    KASSERINE = "Kasserine", "Kasserine"
    SIDI_BOUZID = "Sidi_Bouzid", "Sidi Bouzid"
    GAFSA = "Gafsa", "Gafsa"
    KAIROUAN = "Kairouan", "Kairouan"


GOVERNORATE_COORDS = {
    "Kasserine": (35.1676, 8.8365),
    "Sidi_Bouzid": (35.0382, 9.4849),
    "Gafsa": (34.4250, 8.7842),
    "Kairouan": (35.6781, 10.0963),
}


class StakeholderUser(AbstractUser):
    class Role(models.TextChoices):
        COOP_MEMBER = "COOP_MEMBER", "Farmer / Citizen / Field Operator"
        REGIONAL_AUDITOR = "REGIONAL_AUDITOR", "Regional GDA Auditor"
        NATIONAL_ADMIN = "NATIONAL_ADMIN", "Governorate / National Ministry Admin"
        AGENT_SERVICE = "AGENT_SERVICE", "Autonomous AI Agent & MCP Service Account"

    role = models.CharField(max_length=24, choices=Role.choices, default=Role.COOP_MEMBER)
    governorate = models.CharField(
        max_length=64, choices=Governorate.choices, db_index=True, default=Governorate.KASSERINE
    )
    wallet_address = models.CharField(max_length=42, blank=True, null=True)
    preferred_dialect = models.CharField(max_length=16, default="ar-TN")

    class Meta:
        indexes = [models.Index(fields=["role", "governorate"])]

    def __str__(self):
        return f"{self.username} ({self.role})"


class CooperativeUnit(models.Model):
    """A GDA (Groupement de Developpement Agricole) sharing one aquifer quota."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    governorate = models.CharField(max_length=64, choices=Governorate.choices, db_index=True)
    daily_quota_limit = models.FloatField(
        validators=[MinValueValidator(0.0)], help_text="Max daily water quota for the GDA (m3/day)"
    )
    aquifer_name = models.CharField(max_length=120, blank=True)
    contract_address = models.CharField(max_length=42, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["governorate", "name"]
        constraints = [
            models.UniqueConstraint(fields=["governorate", "name"], name="uniq_coop_name_per_governorate"),
            models.CheckConstraint(condition=models.Q(daily_quota_limit__gte=0), name="coop_quota_non_negative"),
        ]

    def __str__(self):
        return f"{self.name} [{self.governorate}]"


class ResourceNodePlot(models.Model):
    """A farmer plot / borehole equipped with sensors and a valve."""

    coop = models.ForeignKey(CooperativeUnit, on_delete=models.CASCADE, related_name="nodes")
    owner = models.ForeignKey(StakeholderUser, on_delete=models.CASCADE, related_name="owned_nodes")
    node_code = models.CharField(max_length=32, unique=True)
    crop_or_sector_type = models.CharField(max_length=64)
    area_ha = models.FloatField(default=1.0, validators=[MinValueValidator(0.01)])
    allocated_share_pct = models.FloatField(
        default=10.0, validators=[MinValueValidator(0.0), MaxValueValidator(100.0)]
    )
    is_valve_or_dispatch_active = models.BooleanField(default=False)
    # private data: NEVER sent on-chain (only inside the salted commitment)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["node_code"]
        indexes = [models.Index(fields=["coop", "node_code"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(allocated_share_pct__gte=0) & models.Q(allocated_share_pct__lte=100),
                name="node_share_pct_0_100",
            )
        ]

    @property
    def daily_quota_m3(self) -> float:
        return round(self.coop.daily_quota_limit * self.allocated_share_pct / 100.0, 3)

    def __str__(self):
        return self.node_code


class TelemetryReading(models.Model):
    class MetricType(models.TextChoices):
        SOIL_MOISTURE = "MOISTURE", "Soil Moisture (%)"
        AQUIFER_FLOW = "FLOW", "Flow rate (L/min)"
        TEMPERATURE = "TEMP", "Ambient temperature (C)"
        PRESSURE_OR_STOCK = "STOCK", "Piezometer level (m below ground)"

    class Protocol(models.TextChoices):
        GRPC = "gRPC", "gRPC"
        REST = "REST", "REST"
        GRAPHQL = "GraphQL", "GraphQL"

    node = models.ForeignKey(ResourceNodePlot, on_delete=models.CASCADE, related_name="readings")
    timestamp = models.DateTimeField(db_index=True)
    metric_type = models.CharField(max_length=16, choices=MetricType.choices)
    value = models.FloatField()
    ingestion_protocol = models.CharField(max_length=16, choices=Protocol.choices, default=Protocol.GRPC)
    is_injected_anomaly = models.BooleanField(default=False, help_text="Ground-truth label from the simulator")

    class Meta:
        ordering = ["-timestamp"]
        indexes = [models.Index(fields=["node", "metric_type", "-timestamp"])]


class AnomalyAndForecastEvent(models.Model):
    class Severity(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        CRITICAL = "CRITICAL", "Critical Breach / Leak / Diversion"

    node = models.ForeignKey(ResourceNodePlot, on_delete=models.CASCADE, related_name="anomalies")
    reading = models.ForeignKey(TelemetryReading, on_delete=models.SET_NULL, null=True, blank=True)
    detected_at = models.DateTimeField(auto_now_add=True)
    anomaly_type = models.CharField(max_length=64)
    severity = models.CharField(max_length=16, choices=Severity.choices)
    isolation_forest_score = models.FloatField()
    rolling_z_score = models.FloatField(default=0.0)
    forecasted_deficit_24h = models.FloatField(default=0.0)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-detected_at"]
        indexes = [models.Index(fields=["node", "-detected_at"]), models.Index(fields=["severity"])]


class AgentLoopExecution(models.Model):
    class Status(models.TextChoices):
        RUNNING = "RUNNING", "Running"
        AWAITING_APPROVAL = "AWAITING_APPROVAL", "Awaiting human/auditor approval"
        SETTLED = "SETTLED", "Settled on-chain"
        ANSWERED = "ANSWERED", "Information request answered (no settlement)"
        REJECTED = "REJECTED", "Rejected / escalated"
        FAILED = "FAILED", "Failed"

    thread_id = models.CharField(max_length=64, db_index=True)
    trigger_source = models.CharField(max_length=64)  # Darja_Voice, Darja_SMS, gRPC_Anomaly, Scheduled_Audit
    node = models.ForeignKey(
        ResourceNodePlot, on_delete=models.SET_NULL, null=True, blank=True, related_name="agent_executions"
    )
    darja_transcript = models.TextField(blank=True)
    parsed_intent_json = models.JSONField(default=dict)
    mcp_tools_invoked = models.JSONField(default=list)
    skills_executed = models.JSONField(default=list)
    reasoning_trace = models.JSONField(default=list)
    final_recommendation = models.TextField(blank=True)
    confidence_score = models.FloatField(default=0.0)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.RUNNING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["node", "-created_at"]), models.Index(fields=["status"])]


class OnChainZKReceipt(models.Model):
    agent_execution = models.OneToOneField(AgentLoopExecution, on_delete=models.CASCADE, related_name="zk_receipt")
    zk_commitment_hash = models.CharField(max_length=66, unique=True)
    public_inputs_json = models.JSONField(default=dict)
    tx_hash = models.CharField(max_length=66, unique=True)
    block_number = models.PositiveIntegerField()
    network_name = models.CharField(max_length=32, default="Foundry-Anvil-Local")
    contract_address = models.CharField(max_length=42, blank=True)
    gas_used = models.PositiveIntegerField(default=0)
    is_verified_on_chain = models.BooleanField(default=True)
    # witness (node id, exact allocation, salt): OFF-chain only, readable by auditors/admins
    private_opening_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class WeatherBulletin(models.Model):
    """Pushed daily at 06:00 by the n8n Open-Meteo workflow."""

    governorate = models.CharField(max_length=64, choices=Governorate.choices, db_index=True)
    date = models.DateField()
    et0_mm = models.FloatField(help_text="FAO-56 reference evapotranspiration (mm/day)")
    temp_max_c = models.FloatField()
    humidity_pct = models.FloatField(default=40.0)
    sirocco_alert = models.BooleanField(default=False)
    source = models.CharField(max_length=64, default="open-meteo/n8n")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]
        constraints = [models.UniqueConstraint(fields=["governorate", "date"], name="uniq_weather_per_day")]
