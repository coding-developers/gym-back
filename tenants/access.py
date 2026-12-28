"""
De qual cliente é o acesso.

O painel descobre o cliente pelo endereço e avisa a API no cabeçalho X-Tenant: o slug do cliente ou
"central" para a administração da plataforma. Sem o cabeçalho (API direta ou instalação sem
subdomínios), vale só o vínculo do usuário. Em todos os casos, os dados vêm do vínculo, nunca do cabeçalho.
"""
from .models import Tenant

CENTRAL = "central"
SUSPENDED = "O acesso desta empresa está suspenso. Fale com o suporte."


def tenant_of(user):
    if not hasattr(user, "_tenant"):
        user._tenant = Tenant.objects.filter(pk=user.tenant_id).first() if user.tenant_id else None
    return user._tenant


def belongs_here(user, slug):
    """O usuário pode entrar por este endereço?"""
    if not slug:
        return True
    if slug == CENTRAL:
        return user.level == "platform"
    tenant = tenant_of(user)
    return tenant is not None and tenant.slug == slug


def is_suspended(user):
    tenant = tenant_of(user)
    return tenant is not None and tenant.status != "active"
