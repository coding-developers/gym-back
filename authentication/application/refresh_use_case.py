from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from authentication.application.session import build_session
from gym.models import User as GymUser
from tenants.access import belongs_here, is_suspended


class RefreshUseCase:
    def execute(self, refresh_token: str, tenant: str | None = None) -> dict:
        try:
            token = RefreshToken(refresh_token)
        except TokenError:
            raise ValueError("Refresh token inválido ou expirado.")
        user = GymUser.objects.filter(
            pk=token.get("user_id"), status="active", deleted_at__isnull=True
        ).first()
        if user is None or token.get("version") != user.token_version:
            raise ValueError("Sessão encerrada. Entre novamente.")
        if is_suspended(user) or not belongs_here(user, tenant):
            raise ValueError("Sessão encerrada. Entre novamente.")
        return build_session(user)
