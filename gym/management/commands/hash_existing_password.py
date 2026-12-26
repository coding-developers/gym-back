from django.core.management.base import BaseCommand
from django.contrib.auth.hashers import identify_hasher, is_password_usable, make_password
from gym.models import User


class Command(BaseCommand):
    help = "Aplica hash nas senhas em texto puro existentes no banco"

    @staticmethod
    def has_hash(password):
        try:
            identify_hasher(password)
            return True
        except ValueError:
            return False

    def handle(self, *args, **kwargs):
        users = User.objects.all()
        total = 0

        for user in users:
            if is_password_usable(user.password) and not self.has_hash(user.password):
                user.password = make_password(user.password)
                user.save(update_fields=["password"])
                total += 1
                self.stdout.write(f"  OK {user.email}")

        self.stdout.write(self.style.SUCCESS(f"\n{total} senha(s) atualizadas."))
