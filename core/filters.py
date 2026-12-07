import django_filters

from .models import AnomalyAndForecastEvent, TelemetryReading


class TelemetryFilter(django_filters.FilterSet):
    node_code = django_filters.CharFilter(field_name="node__node_code")
    governorate = django_filters.CharFilter(field_name="node__coop__governorate")
    since = django_filters.IsoDateTimeFilter(field_name="timestamp", lookup_expr="gte")
    until = django_filters.IsoDateTimeFilter(field_name="timestamp", lookup_expr="lte")

    class Meta:
        model = TelemetryReading
        fields = ["metric_type", "ingestion_protocol", "node_code", "governorate"]


class AnomalyFilter(django_filters.FilterSet):
    node_code = django_filters.CharFilter(field_name="node__node_code")
    governorate = django_filters.CharFilter(field_name="node__coop__governorate")
    min_score = django_filters.NumberFilter(field_name="isolation_forest_score", lookup_expr="gte")

    class Meta:
        model = AnomalyAndForecastEvent
        fields = ["severity", "anomaly_type", "node_code", "governorate"]
