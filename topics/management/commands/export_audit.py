from django.core.management.base import BaseCommand
from topics.models import CaseAuditLog
import json

class Command(BaseCommand):
    help = 'Export CaseAuditLog entries as JSON. Use --trial=<id> to filter.'

    def add_arguments(self, parser):
        parser.add_argument('--trial', type=int, help='Trial ID to filter')
        parser.add_argument('--output', type=str, help='Output file path (default stdout)')

    def handle(self, *args, **options):
        qs = CaseAuditLog.objects.all().order_by('created_at')
        if options.get('trial'):
            qs = qs.filter(trial_id=options['trial'])
        data = []
        for obj in qs:
            data.append({
                'trial_id': obj.trial_id,
                'event_type': obj.event_type,
                'payload': obj.payload,
                'event_hash': obj.event_hash,
                'created_at': obj.created_at.isoformat(),
            })
        out = json.dumps(data, ensure_ascii=False, indent=2)
        if options.get('output'):
            with open(options['output'], 'w', encoding='utf-8') as f:
                f.write(out)
            self.stdout.write(self.style.SUCCESS(f'Wrote {qs.count()} entries to {options["output"]}'))
        else:
            self.stdout.write(out)
