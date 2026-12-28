from getpass import getpass

from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from company.models import Company
from gym.models import User
from tenants.models import Tenant
from tenants.serializers import clean_domain


class Command(BaseCommand):
    help = (
        "Cria um acesso pelo terminal: --central para a administração da plataforma ou "
        "--cliente para o administrador de um cliente que já existe."
    )

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--nome")
        kind = parser.add_mutually_exclusive_group(required=True)
        kind.add_argument("--central", action="store_true", help="Acesso ao painel central")
        kind.add_argument("--cliente", metavar="DOMINIO", help="Domínio do cliente")
        parser.add_argument(
            "--assumir-academias", action="store_true",
            help="Passa para o cliente as academias que estão sem cliente",
        )

    def handle(self, *args, email, nome=None, central=False, cliente=None, assumir_academias=False, **options):
        email = email.strip().lower()
        tenant = None
        if cliente:
            tenant = Tenant.objects.filter(domain=clean_domain(cliente)).first()
            if tenant is None:
                raise CommandError("Cliente não encontrado. Crie-o no painel central.")
        elif assumir_academias:
            raise CommandError("--assumir-academias precisa de --cliente.")
        level = "platform" if central else "admin"
        user = User.objects.filter(email__iexact=email, deleted_at__isnull=True).first()
        if user is None:
            if not nome:
                raise CommandError("Informe --nome para criar o acesso.")
            password = getpass("Senha: ")
            if password != getpass("Repita a senha: "):
                raise CommandError("As senhas não conferem.")
            try:
                validate_password(password)
            except ValidationError as e:
                raise CommandError(" ".join(e.messages))
            User.objects.create(
                email=email, full_name=nome, level=level, tenant_id=tenant and tenant.pk,
                password=make_password(password),
            )
            self.stdout.write(f"Acesso de {email} criado.")
        elif (user.level, user.tenant_id) != (level, tenant and tenant.pk):
            raise CommandError("Este e-mail já pertence a outra pessoa ou cliente.")
        if assumir_academias:
            gyms = Company.objects.filter(tenant_id__isnull=True)
            ids = list(gyms.values_list("pk", flat=True))
            gyms.update(tenant_id=tenant.pk)
            User.objects.filter(gym_id__in=ids, tenant_id__isnull=True).update(tenant_id=tenant.pk)
            self.stdout.write(f"{len(ids)} academia(s) sem cliente agora são de {tenant.name}.")
