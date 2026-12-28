from django.contrib.auth.hashers import check_password, make_password
from django.db.models import F
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from authentication.application.session import build_session, describe_user
from authentication.domain.exceptions import InactiveUserError, InvalidCredentialsError
from gym.serializers import check_password_strength

from .application.login_use_case import LoginUseCase
from .application.refresh_use_case import RefreshUseCase
from .serializers import ChangePasswordSerializer, LoginSerializer, RefreshSerializer


class LoginThrottle(SimpleRateThrottle):
    """Limita tentativas por e-mail + IP."""

    scope = "login"

    def get_cache_key(self, request, view):
        email = str(request.data.get("email", "")).strip().lower()[:255]
        return self.cache_format % {
            "scope": self.scope, "ident": f"{hash_key(email)}-{self.get_ident(request)}"
        }


class LoginIPThrottle(SimpleRateThrottle):
    scope = "login_ip"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


def hash_key(value):
    import hashlib

    return hashlib.sha256(value.encode()).hexdigest()[:32]


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle, LoginIPThrottle]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            return Response(LoginUseCase().execute(
                **serializer.validated_data, tenant=request.headers.get("X-Tenant")
            ))
        except InvalidCredentialsError as e:
            return Response({"detail": str(e)}, status=status.HTTP_401_UNAUTHORIZED)
        except InactiveUserError as e:
            return Response({"detail": str(e)}, status=status.HTTP_403_FORBIDDEN)


class RefreshView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            return Response(RefreshUseCase().execute(
                serializer.validated_data["refresh"], tenant=request.headers.get("X-Tenant")
            ))
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_401_UNAUTHORIZED)


class MeView(APIView):
    """Usuário logado, permissões e academias."""

    def get(self, request):
        return Response(describe_user(request.user))


class ChangePasswordView(APIView):
    """Troca a própria senha e encerra as outras sessões."""

    throttle_classes = [LoginIPThrottle]

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        if not check_password(serializer.validated_data["current_password"], user.password):
            raise serializers.ValidationError({"current_password": ["Senha atual incorreta."]})
        new = check_password_strength(serializer.validated_data["new_password"])
        type(user).objects.filter(pk=user.pk).update(
            password=make_password(new), token_version=F("token_version") + 1
        )
        user.refresh_from_db()
        return Response(build_session(user))


class LogoutView(APIView):
    """Encerra todas as sessões do usuário."""

    def post(self, request):
        type(request.user).objects.filter(pk=request.user.pk).update(
            token_version=F("token_version") + 1
        )
        return Response(None)
