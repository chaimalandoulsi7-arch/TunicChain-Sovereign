"""Role-based permission classes for the 4 Tunisian stakeholder roles."""
from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import StakeholderUser

R = StakeholderUser.Role


def _role(request):
    u = request.user
    return getattr(u, "role", None) if u and u.is_authenticated else None


class IsCoopMember(BasePermission):
    def has_permission(self, request, view):
        return _role(request) in {R.COOP_MEMBER, R.REGIONAL_AUDITOR, R.NATIONAL_ADMIN, R.AGENT_SERVICE}


class IsRegionalAuditor(BasePermission):
    def has_permission(self, request, view):
        return _role(request) in {R.REGIONAL_AUDITOR, R.NATIONAL_ADMIN}


class IsNationalAdmin(BasePermission):
    def has_permission(self, request, view):
        return _role(request) == R.NATIONAL_ADMIN


class IsAgentService(BasePermission):
    def has_permission(self, request, view):
        return _role(request) in {R.AGENT_SERVICE, R.NATIONAL_ADMIN}


class ReadAnyWriteAdmin(BasePermission):
    """Everyone authenticated reads; only national admins write."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return _role(request) is not None
        return _role(request) == R.NATIONAL_ADMIN


class TelemetryWritePermission(BasePermission):
    """Telemetry can be pushed over REST by field operators, agents or admins."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return _role(request) is not None
        return _role(request) in {R.COOP_MEMBER, R.AGENT_SERVICE, R.NATIONAL_ADMIN}


def scope_queryset_by_role(qs, user, node_path="node"):
    """Row-level scoping: farmers see their plots, auditors their governorate, admins/agents all."""
    prefix = f"{node_path}__" if node_path else ""
    if user.role in {R.NATIONAL_ADMIN, R.AGENT_SERVICE}:
        return qs
    if user.role == R.REGIONAL_AUDITOR:
        return qs.filter(**{f"{prefix}coop__governorate": user.governorate})
    return qs.filter(**{f"{prefix}owner": user})
