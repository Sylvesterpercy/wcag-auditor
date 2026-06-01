from django.core.management.base import BaseCommand
from analyzer.models import PageResult


class Command(BaseCommand):
    help = 'Recalculate compliance_status for all existing PageResult records using Option B logic'

    def handle(self, *args, **options):
        results = PageResult.objects.all().select_related('page')
        updated = 0

        for result in results:
            critical = result.critical_count
            serious = result.serious_count
            moderate = result.moderate_count
            minor = result.minor_count
            total = result.total_issues

            if total == 0:
                new_status = 'pass'
            elif critical > 0 or serious > 0:
                new_status = 'fail'
            else:
                new_status = 'partial'

            if result.compliance_status != new_status:
                result.compliance_status = new_status
                result.save(update_fields=['compliance_status'])
                updated += 1

        self.stdout.write(self.style.SUCCESS(
            f'Done. Updated {updated} of {results.count()} page results.'
        ))
