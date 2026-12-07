from django.core.management.base import BaseCommand

from topics.models import SitePhaseConfig


class Command(BaseCommand):
    help = 'Set the site phase to PIONEER or NORMAL.'

    def add_arguments(self, parser):
        parser.add_argument('phase', choices=('PIONEER', 'NORMAL'))

    def handle(self, *args, **options):
        phase = options['phase']
        config, _created = SitePhaseConfig.objects.get_or_create(pk=1)
        if config.phase == phase:
            self.stdout.write(f'Site phase is already {phase}.')
            return
        config.phase = phase
        config.save(update_fields=['phase'])
        self.stdout.write(self.style.SUCCESS(f'Site phase set to {phase}.'))
