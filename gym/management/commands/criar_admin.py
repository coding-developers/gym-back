from getpass import getpass

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError

from company.models import Company
from gym.models import User


class Command(BaseCommand):
    help = "Cria um administrador (dono de academias). Não existe cadastro público de admin."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--nome")
        parser.add_argument(
            "--assumir-academias", action="store_true",
            help="Torna este admin o dono das academias que estão sem dono",
        )

    def handle(self, *args, email, nome=None, assumir_academias=False, **options):
        email = email.strip().lower()
        user = User.objects.filter(email__iexact=email, deleted_at__isnull=True).first()
        if user is None:
            if not nome:
                raise CommandError("Informe --nome para criar o administrador.")
            password = getpass("Senha: ")
            if password != getpass("Repita a senha: "):
                raise CommandError("As senhas não conferem.")
            try:
                validate_password(password)
            except ValidationError as e:
                raise CommandError(" ".join(e.messages))
            user = User.objects.create(
                email=email, full_name=nome, level="admin", password=make_password(password)
            )
            self.stdout.write(f"Administrador {email} criado.")
        elif user.level != "admin":
            raise CommandError("Este e-mail já pertence a um aluno ou funcionário.")
        if assumir_academias:
            total = Company.objects.filter(owner_id__isnull=True).update(owner_id=user.pk)
            self.stdout.write(f"{total} academia(s) sem dono agora são de {email}.")
