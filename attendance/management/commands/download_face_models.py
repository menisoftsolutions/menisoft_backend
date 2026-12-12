from django.core.management.base import BaseCommand

from attendance.faces import DETECTOR, MODEL, load_models


class Command(BaseCommand):
    help = "Load the face check-in models, fetching their weights if they are not here yet."

    def handle(self, *args, **options):
        load_models()
        self.stdout.write(f'{MODEL} and {DETECTOR}: ready')
