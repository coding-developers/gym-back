"""
De qual cliente é o acesso.

O painel descobre o cliente pelo endereço e avisa a API no cabeçalho X-Tenant: o domínio do cliente ou
"central" para a administração da plataforma. Sem o cabeçalho (API direta ou instalação
de um endereço só), vale só o vínculo do usuário. Em todos os casos, os dados vêm do vínculo, nunca do cabeçalho.
"""
from .models import Tenant

CENTRAL = "central"
SUSPENDED = "O acesso desta empresa está suspenso. Fale com o suporte."


def tenant_of(user):
    if not hasattr(user, "_tenant"):
        user._tenant = Tenant.objects.filter(pk=user.tenant_id).first() if user.tenant_id else None
    return user._tenant


def belongs_here(user, address):
    """O usuário pode entrar por este endereço?"""
    if not address:
        return True
    if address == CENTRAL:
        return user.level == "platform"
    tenant = tenant_of(user)
    return tenant is not None and tenant.domain == address


def is_suspended(user):
    tenant = tenant_of(user)
    return tenant is not None and tenant.status != "active"
