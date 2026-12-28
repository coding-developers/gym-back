from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed, InvalidToken

from tenants.access import SUSPENDED, belongs_here, is_suspended


class GymJWTAuthentication(JWTAuthentication):
    """
    Custom JWT authentication that resolves the user from gym.User
    instead of django.contrib.auth.User, eliminating the auth_user dependency.
    """

    def authenticate(self, request):
        result = super().authenticate(request)
        if result and not belongs_here(result[0], request.headers.get("X-Tenant")):
            raise AuthenticationFailed("Esta sessão é de outro endereço.")
        return result

    def get_user(self, validated_token):
        from gym.models import User as GymUser

        user_id = validated_token.get("user_id")
        if not user_id:
            raise InvalidToken("Token sem user_id.")

        try:
            user = GymUser.objects.get(pk=user_id, deleted_at__isnull=True)
        except GymUser.DoesNotExist:
            raise AuthenticationFailed("Usuário não encontrado.")

        if user.status != "active":
            raise AuthenticationFailed("Usuário inativo.")

        if validated_token.get("version") != user.token_version:
            raise AuthenticationFailed("Sessão encerrada. Entre novamente.")

        if is_suspended(user):
            raise AuthenticationFailed(SUSPENDED)

        return user
