from django.contrib.auth.hashers import check_password, make_password

from authentication.application.session import build_session
from authentication.domain.exceptions import InactiveUserError, InvalidCredentialsError
from gym.models import User as GymUser
from tenants.access import SUSPENDED, belongs_here, is_suspended
from tenants.models import Tenant


class LoginUseCase:
    @staticmethod
    def find(login, tenant):
        users = GymUser.objects.filter(deleted_at__isnull=True)
        if "@" in login:
            return users.filter(email__iexact=login).first()
        users = users.filter(username=login)
        if tenant:
            users = users.filter(tenant_id__in=Tenant.objects.filter(domain=tenant).values("pk"))
        # Sem endereço, o mesmo usuário pode existir em dois clientes: aí só o e-mail serve
        found = list(users[:2])
        return found[0] if len(found) == 1 else None

    def execute(self, login: str, password: str, tenant: str | None = None) -> dict:
        user = self.find(login.strip().lower(), tenant)
        if user is None:
            make_password(password)  # mesmo tempo de resposta de um acesso que existe
            raise InvalidCredentialsError("Credenciais inválidas.")
        if not check_password(password, user.password):
            raise InvalidCredentialsError("Credenciais inválidas.")
        # Mesma resposta de senha errada: não revela que o acesso existe em outro cliente
        if not belongs_here(user, tenant):
            raise InvalidCredentialsError("Credenciais inválidas.")
        if user.status != "active":
            raise InactiveUserError("Usuário inativo.")
        if is_suspended(user):
            raise InactiveUserError(SUSPENDED)
        return build_session(user)
