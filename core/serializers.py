from django.contrib.auth import password_validation
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import (
    AgentLoopExecution,
    AnomalyAndForecastEvent,
    CooperativeUnit,
    OnChainZKReceipt,
    ResourceNodePlot,
    StakeholderUser,
    TelemetryReading,
    WeatherBulletin,
)

ETH_ADDR_RE = r"^0x[a-fA-F0-9]{40}$"


# ------------------------------------------------------------------ auth
class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    wallet_address = serializers.RegexField(ETH_ADDR_RE, required=False, allow_null=True, allow_blank=True)

    class Meta:
        model = StakeholderUser
        fields = ["id", "username", "email", "password", "role", "governorate", "wallet_address", "preferred_dialect"]

    def validate_role(self, value):
        # Privileged roles cannot self-register: only a NATIONAL_ADMIN can create them.
        request = self.context.get("request")
        privileged = {StakeholderUser.Role.NATIONAL_ADMIN, StakeholderUser.Role.AGENT_SERVICE, StakeholderUser.Role.REGIONAL_AUDITOR}
        if value in privileged:
            u = getattr(request, "user", None)
            if not (u and u.is_authenticated and u.role == StakeholderUser.Role.NATIONAL_ADMIN):
                raise serializers.ValidationError("Only a NATIONAL_ADMIN can create privileged accounts.")
        return value

    def validate_password(self, value):
        password_validation.validate_password(value)
        return value

    def create(self, validated):
        pwd = validated.pop("password")
        user = StakeholderUser(**validated)
        user.set_password(pwd)
        user.save()
        return user


class TunicTokenObtainPairSerializer(TokenObtainPairSerializer):
    """JWT embedding role, governorate and wallet_address (spec 4.2)."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["username"] = user.username
        token["role"] = user.role
        token["governorate"] = user.governorate
        token["wallet_address"] = user.wallet_address or ""
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        data["user"] = UserSerializer(self.user).data
        return data


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = StakeholderUser
        fields = ["id", "username", "email", "role", "governorate", "wallet_address", "preferred_dialect"]


# ------------------------------------------------------------------ domain
class ResourceNodePlotSerializer(serializers.ModelSerializer):
    daily_quota_m3 = serializers.FloatField(read_only=True)
    owner_username = serializers.CharField(source="owner.username", read_only=True)

    class Meta:
        model = ResourceNodePlot
        fields = [
            "id", "coop", "owner", "owner_username", "node_code", "crop_or_sector_type", "area_ha",
            "allocated_share_pct", "is_valve_or_dispatch_active", "daily_quota_m3",
        ]


class CooperativeUnitSerializer(serializers.ModelSerializer):
    node_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = CooperativeUnit
        fields = ["id", "name", "governorate", "daily_quota_limit", "aquifer_name", "contract_address", "created_at", "node_count"]
        read_only_fields = ["contract_address", "created_at"]


class TelemetryReadingSerializer(serializers.ModelSerializer):
    node_code = serializers.SlugRelatedField(source="node", slug_field="node_code", queryset=ResourceNodePlot.objects.all())

    class Meta:
        model = TelemetryReading
        fields = ["id", "node_code", "timestamp", "metric_type", "value", "ingestion_protocol", "is_injected_anomaly"]
        read_only_fields = ["ingestion_protocol"]

    def validate(self, attrs):
        v, m = attrs["value"], attrs["metric_type"]
        bounds = {"MOISTURE": (0, 100), "FLOW": (0, 5000), "TEMP": (-15, 60), "STOCK": (0, 800)}
        lo, hi = bounds[m]
        if not lo <= v <= hi:
            raise serializers.ValidationError({"value": f"{m} must be within [{lo}, {hi}]"})
        return attrs

    def create(self, validated):
        validated["ingestion_protocol"] = TelemetryReading.Protocol.REST
        return super().create(validated)


class AnomalySerializer(serializers.ModelSerializer):
    node_code = serializers.CharField(source="node.node_code", read_only=True)
    governorate = serializers.CharField(source="node.coop.governorate", read_only=True)

    class Meta:
        model = AnomalyAndForecastEvent
        fields = [
            "id", "node", "node_code", "governorate", "detected_at", "anomaly_type", "severity",
            "isolation_forest_score", "rolling_z_score", "forecasted_deficit_24h", "details",
        ]


class ZKReceiptSerializer(serializers.ModelSerializer):
    thread_id = serializers.CharField(source="agent_execution.thread_id", read_only=True)

    class Meta:
        model = OnChainZKReceipt
        fields = [
            "id", "thread_id", "zk_commitment_hash", "public_inputs_json", "tx_hash", "block_number",
            "network_name", "contract_address", "is_verified_on_chain", "created_at",
        ]


class AgentLoopExecutionSerializer(serializers.ModelSerializer):
    zk_receipt = ZKReceiptSerializer(read_only=True)
    node_code = serializers.CharField(source="node.node_code", read_only=True, default=None)

    class Meta:
        model = AgentLoopExecution
        fields = [
            "id", "thread_id", "trigger_source", "node_code", "darja_transcript", "parsed_intent_json",
            "mcp_tools_invoked", "skills_executed", "reasoning_trace", "final_recommendation",
            "confidence_score", "status", "created_at", "zk_receipt",
        ]


class WeatherBulletinSerializer(serializers.ModelSerializer):
    class Meta:
        model = WeatherBulletin
        fields = ["id", "governorate", "date", "et0_mm", "temp_max_c", "humidity_pct", "sirocco_alert", "source"]
        validators = []  # upsert handled in view

    def create(self, validated):
        obj, _ = WeatherBulletin.objects.update_or_create(
            governorate=validated["governorate"], date=validated["date"], defaults=validated
        )
        return obj
