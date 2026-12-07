from django.core.management.base import BaseCommand

from ml.evaluation import evaluate, train_detectors, write_report


class Command(BaseCommand):
    help = "Train IsolationForest detectors on simulator data and write the P/R/F1 evaluation report."

    def handle(self, *args, **opts):
        dets = train_detectors()
        path = write_report(evaluate(dets))
        self.stdout.write(self.style.SUCCESS(f"models saved in ml/models/, report: {path}"))
        self.stdout.write(path.read_text())
