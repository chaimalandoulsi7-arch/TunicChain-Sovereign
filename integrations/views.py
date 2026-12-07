from django.conf import settings
from rest_framework import status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import StakeholderUser
from core.serializers import WeatherBulletinSerializer


class IsN8nOrAdmin(BasePermission):
    """n8n authenticates with the shared X-Tunic-Token header; humans with an admin/agent JWT."""

    def has_permission(self, request, view):
        token = settings.TUNIC.get("N8N_INBOUND_TOKEN")
        if token and request.headers.get("X-Tunic-Token") == token:
            return True
        u = request.user
        return bool(u and u.is_authenticated and u.role in {StakeholderUser.Role.NATIONAL_ADMIN, StakeholderUser.Role.AGENT_SERVICE})


class ExternalWeatherView(APIView):
    """POST /api/v1/external-weather/ - daily Open-Meteo ET0 / Sirocco bulletin from the n8n 06:00 cron."""

    permission_classes = [IsN8nOrAdmin]

    def post(self, request):
        many = isinstance(request.data, list)
        ser = WeatherBulletinSerializer(data=request.data, many=many)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, status=status.HTTP_201_CREATED)

    def get(self, request):
        from core.models import WeatherBulletin

        return Response(WeatherBulletinSerializer(WeatherBulletin.objects.all()[:50], many=True).data)
