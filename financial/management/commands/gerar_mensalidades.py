from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from company.models import Company
from financial.application.billing import generate_charges


class Command(BaseCommand):
    help = "Gera as mensalidades do mês de todas as academias. Agende para rodar todo dia; não duplica."

    def add_arguments(self, parser):
        parser.add_argument("--mes", help="AAAA-MM (padrão: mês atual)")

    def handle(self, *args, mes=None, **options):
        try:
            month = datetime.strptime(mes, "%Y-%m").date() if mes else timezone.localdate()
        except ValueError:
            raise CommandError("Use --mes AAAA-MM.")
        gyms = Company.objects.filter(deleted_at__isnull=True).exclude(status="inactive")
        total = generate_charges(list(gyms.values_list("pk", flat=True)), month)
        self.stdout.write(f"{total} mensalidade(s) gerada(s) para {month:%m/%Y}.")
