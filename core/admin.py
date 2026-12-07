from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from . import models


@admin.register(models.StakeholderUser)
class StakeholderUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("TunicChain", {"fields": ("role", "governorate", "wallet_address", "preferred_dialect")}),)
    list_display = ("username", "role", "governorate", "is_staff")
    list_filter = ("role", "governorate")


for m in [
    models.CooperativeUnit,
    models.ResourceNodePlot,
    models.TelemetryReading,
    models.AnomalyAndForecastEvent,
    models.AgentLoopExecution,
    models.OnChainZKReceipt,
    models.WeatherBulletin,
]:
    admin.site.register(m)
