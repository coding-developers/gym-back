from rest_framework_simplejwt.tokens import RefreshToken

from company.models import Company
from core.access import allowed_gym_ids, user_permissions
from tenants.access import tenant_of


def build_session(user):
    """Tokens e tudo o que o painel precisa para montar o menu do usuário."""
    refresh = RefreshToken()
    refresh["user_id"] = user.pk
    refresh["email"] = user.email
    refresh["level"] = user.level
    refresh["version"] = user.token_version
    return {
        "access": str(refresh.access_token),
        "refresh": str(refresh),
        **describe_user(user),
    }


def describe_user(user):
    gyms = Company.objects.filter(pk__in=allowed_gym_ids(user)).order_by("name")
    tenant = tenant_of(user)
    return {
        "user_id": user.pk,
        "username": user.full_name,
        "email": user.email,
        "login": user.username or user.email,
        "level": user.level,
        "avatar_url": user.avatar_url,
        "permissions": sorted(user_permissions(user)),
        "tenant": tenant and {f: getattr(tenant, f) for f in ("name", "domain", "logo", "accent")},
        "gyms": list(gyms.values("id", "name", "logo")),
    }
