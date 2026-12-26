from django.contrib.auth.hashers import check_password, make_password

from authentication.application.session import build_session
from authentication.domain.exceptions import InactiveUserError, InvalidCredentialsError
from gym.models import User as GymUser


class LoginUseCase:
    def execute(self, email: str, password: str) -> dict:
        user = GymUser.objects.filter(
            email__iexact=email.strip(), deleted_at__isnull=True
        ).first()
        if user is None:
            make_password(password)  # mesmo tempo de resposta de um e-mail que existe
            raise InvalidCredentialsError("Credenciais inválidas.")
        if not check_password(password, user.password):
            raise InvalidCredentialsError("Credenciais inválidas.")
        if user.status != "active":
            raise InactiveUserError("Usuário inativo.")
        return build_session(user)
