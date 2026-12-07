from django.dispatch import receiver

from core.signals import telemetry_batch_ingested


@receiver(telemetry_batch_ingested)
def run_detector_on_batch(sender, readings, protocol, **kwargs):
    from .service import process_readings

    return process_readings(readings)
