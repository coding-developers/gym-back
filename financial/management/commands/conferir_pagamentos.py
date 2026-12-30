from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from financial.application.online import sync
from financial.mercadopago import GatewayError
from financial.models import Checkout


class Command(BaseCommand):
    help = "Confere no Mercado Pago as páginas de pagamento recentes, caso algum aviso não tenha chegado."

    def add_arguments(self, parser):
        parser.add_argument("--horas", type=int, default=240, help="Só as páginas abertas nas últimas N horas")

    def handle(self, *args, horas=240, **options):
        recent = Checkout.objects.filter(created_at__gte=timezone.now() - timedelta(hours=horas))
        failed = 0
        for checkout in recent.exclude(online_payments__outcome__in=("settled", "review", "reviewed")):
            try:
                sync(checkout)
            except GatewayError:
                failed += 1
        self.stdout.write(f"Pagamentos online conferidos. Falhas: {failed}.")
