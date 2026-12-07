"""Seed realistic Track-1 demo data: 4 governorates, GDAs, plots, the 4 stakeholder roles, weather."""
from datetime import date

from django.core.management.base import BaseCommand

from core.models import CooperativeUnit, ResourceNodePlot, StakeholderUser, WeatherBulletin

PASSWORD = "Tunic2026!"
COOPS = [
    # name, governorate, daily quota m3, aquifer, [(node, crop, area_ha, share%, lat, lon, owner)]
    ("GDA Foussana", "Kasserine", 1200, "Nappe de Foussana", [
        ("KAS-001", "Olive (Chemlali)", 2.0, 10, 35.142, 8.627, "farmer_kas1"),
        ("KAS-002", "Apple orchard", 1.5, 12, 35.151, 8.640, "farmer_kas2"),
        ("KAS-003", "Durum wheat", 4.0, 15, 35.163, 8.601, "farmer_kas1"),
    ]),
    ("GDA Regueb", "Sidi_Bouzid", 1500, "Nappe de Sidi Bouzid", [
        ("SBZ-001", "Tomatoes (greenhouse)", 1.0, 10, 34.858, 9.787, "farmer_sbz1"),
        ("SBZ-002", "Peppers", 1.2, 10, 34.871, 9.772, "farmer_sbz1"),
    ]),
    ("GDA Sened", "Gafsa", 900, "Nappe de Gafsa Nord", [
        ("GAF-001", "Pistachio", 3.0, 14, 34.500, 9.243, "farmer_gaf1"),
        ("GAF-002", "Date palms", 2.5, 14, 34.511, 9.231, "farmer_gaf1"),
    ]),
    ("GDA Haffouz", "Kairouan", 1300, "Nappe de Kairouan", [
        ("KRN-001", "Olive (Chetoui)", 2.2, 12, 35.633, 9.676, "farmer_krn1"),
    ]),
]
WEATHER = [("Kasserine", 6.8, 36.5, 28, False), ("Sidi_Bouzid", 7.4, 39.2, 22, True),
           ("Gafsa", 7.9, 40.1, 18, True), ("Kairouan", 6.5, 35.0, 33, False)]


class Command(BaseCommand):
    help = "Create demo users (password Tunic2026!), cooperatives, plots and weather bulletins (idempotent)."

    def _user(self, username, role, gov, wallet=None, staff=False):
        u, created = StakeholderUser.objects.get_or_create(
            username=username, defaults={"role": role, "governorate": gov, "wallet_address": wallet, "is_staff": staff, "is_superuser": staff})
        if created:
            u.set_password(PASSWORD)
            u.save()
        return u

    def handle(self, *args, **opts):
        R = StakeholderUser.Role
        self._user("admin", R.NATIONAL_ADMIN, "Kasserine", "0x70997970C51812dc3A010C7d01b50e0d17dc79C8", staff=True)
        self._user("auditor_kas", R.REGIONAL_AUDITOR, "Kasserine")
        self._user("auditor_gaf", R.REGIONAL_AUDITOR, "Gafsa")
        self._user("agent_service", R.AGENT_SERVICE, "Kasserine", "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266")
        for name, gov, quota, aquifer, nodes in COOPS:
            coop, _ = CooperativeUnit.objects.update_or_create(
                governorate=gov, name=name, defaults={"daily_quota_limit": quota, "aquifer_name": aquifer})
            for code, crop, area, share, lat, lon, owner in nodes:
                farmer = self._user(owner, R.COOP_MEMBER, gov)
                ResourceNodePlot.objects.update_or_create(node_code=code, defaults=dict(
                    coop=coop, owner=farmer, crop_or_sector_type=crop, area_ha=area, allocated_share_pct=share,
                    latitude=lat, longitude=lon))
        for gov, et0, tmax, hum, sirocco in WEATHER:
            WeatherBulletin.objects.update_or_create(governorate=gov, date=date.today(), defaults=dict(
                et0_mm=et0, temp_max_c=tmax, humidity_pct=hum, sirocco_alert=sirocco, source="seed"))
        self.stdout.write(self.style.SUCCESS(
            f"Seeded {CooperativeUnit.objects.count()} GDAs, {ResourceNodePlot.objects.count()} plots, "
            f"{StakeholderUser.objects.count()} users (password: {PASSWORD})."))
