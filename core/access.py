"""
Controle de acesso: quem pode o quê (permissões) e em quais academias (escopo).

- platform: administração da plataforma. Cuida dos clientes (tenants) e não vê os dados deles.
- admin: administrador de um cliente. Pode tudo nas academias dele (Company.tenant_id).
- personal: funcionário. Acessa só a academia em que está alocado e só o que
  estiver em Staff.permissions, no formato "area.acao" (ex.: "alunos.ver").
- client: aluno. Não tem acesso às rotas de gestão.
"""
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.permissions import BasePermission

CRUD = ("ver", "criar", "editar", "excluir")
AREAS = {
    "academias": ("ver", "editar"),
    "funcionarios": CRUD,
    # graduar: mudar a faixa sem poder mexer no resto do cadastro
    "alunos": (*CRUD, "graduar"),
    "modalidades": CRUD,
    "produtos": CRUD,
    "estoque": ("ver", "criar"),
    "vendas": CRUD,
    "financeiro": CRUD,
    "relatorios": ("ver",),
}
ALL_PERMISSIONS = [f"{area}.{acao}" for area, acoes in AREAS.items() for acao in acoes]

ACTION_TO_PERMISSION = {
    "list": "ver",
    "retrieve": "ver",
    "create": "criar",
    "update": "editar",
    "partial_update": "editar",
    "destroy": "excluir",
}


def _load(user):
    """Carrega academias e permissões uma vez por requisição."""
    if hasattr(user, "_access"):
        return user._access
    from administrative.models import Staff
    from company.models import Company

    # Sem cliente, sem acesso: filtrar por tenant_id=None traria registros soltos
    companies = Company.objects.filter(deleted_at__isnull=True, tenant_id=user.tenant_id)
    gyms, perms = [], set()
    if user.tenant_id is None:
        pass
    elif user.level == "admin":
        gyms = list(companies.values_list("pk", flat=True))
        perms = set(ALL_PERMISSIONS)
    elif user.level == "personal":
        staff = Staff.objects.filter(
            user_id=user.pk, status="active", deleted_at__isnull=True
        ).first()
        if staff and companies.filter(pk=staff.gym_id).exists():
            gyms = [staff.gym_id]
            perms = set(staff.permissions or []) & set(ALL_PERMISSIONS)
    user._access = (gyms, perms)
    return user._access


def allowed_gym_ids(user):
    return _load(user)[0]


def user_permissions(user):
    return _load(user)[1]


def has_perm(user, permission):
    return permission in user_permissions(user)


def requested_gym_ids(request):
    """Academias da consulta: as permitidas ou, com ?gym_id=, só aquela (se permitida)."""
    allowed = allowed_gym_ids(request.user)
    gym_id = request.query_params.get("gym_id")
    if not gym_id:
        return allowed
    if not gym_id.isdigit():
        raise serializers.ValidationError({"gym_id": ["Informe um número."]})
    return [int(gym_id)] if int(gym_id) in allowed else []


class IsAdmin(BasePermission):
    message = "Apenas o administrador pode fazer isso."

    def has_permission(self, request, view):
        return getattr(request.user, "level", None) == "admin"


class IsStudent(BasePermission):
    message = "Esta área é do aluno."

    def has_permission(self, request, view):
        return getattr(request.user, "level", None) == "client"


class AreaPermission(BasePermission):
    """Exige "area.acao" conforme view.area e a ação chamada."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        action = getattr(view, "action", None)
        if action is None and hasattr(view, "action_map"):
            return True  # método não suportado: deixa o DRF responder 405
        needed = getattr(view, "action_permissions", {}).get(action)
        if needed is None:
            needed = f"{view.area}.{ACTION_TO_PERMISSION.get(action, 'ver')}"
        self.message = f"Você não tem a permissão {needed}."
        return has_perm(request.user, needed)


class GymScopedSerializer(serializers.ModelSerializer):
    """Garante que o registro só seja gravado em uma academia do usuário."""

    def validate_gym_id(self, value):
        if value not in allowed_gym_ids(self.context["request"].user):
            raise serializers.ValidationError("Academia não encontrada.")
        return value

    def current(self, attrs, field):
        """Valor que o campo terá depois de gravar."""
        return attrs[field] if field in attrs else getattr(self.instance, field, None)


class GymScopedViewSet(viewsets.ModelViewSet):
    """CRUD com permissão por área, isolamento por academia e exclusão lógica."""

    area = None
    permission_classes = [AreaPermission]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset.none()
        qs = self.queryset.all().filter(gym_id__in=requested_gym_ids(self.request))
        status = self.request.query_params.get("status")
        return self.filter_status(qs, status) if status else qs

    def filter_status(self, qs, status):
        return qs.filter(status=status)

    def perform_destroy(self, instance):
        instance.deleted_at = timezone.now()
        instance.save(update_fields=["deleted_at"])
