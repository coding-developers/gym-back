from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework import viewsets

from company.models import Company
from core.access import (
    AREAS,
    AreaPermission,
    GymScopedViewSet,
    requested_gym_ids,
    user_permissions,
)
from core.renderers import DestroyMixin
from gym.models import User
from modalities.models import Modality
from products.models import Product

from .models import Role, Staff
from .serializers import RoleSerializer, StaffSerializer


class PermissionCatalogView(APIView):
    """Áreas e ações disponíveis, para montar a tela de permissões."""

    def get(self, request):
        return Response([
            {"area": area, "permissions": [f"{area}.{acao}" for acao in acoes]}
            for area, acoes in AREAS.items()
        ])


class RoleViewSet(DestroyMixin, viewsets.ModelViewSet):
    """Cargos: modelos prontos de permissões."""

    area = "funcionarios"
    permission_classes = [AreaPermission]
    queryset = Role.objects.all()
    serializer_class = RoleSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Role.objects.none()
        return Role.objects.filter(tenant_id=self.request.user.tenant_id).order_by("name")

    def perform_create(self, serializer):
        serializer.save(tenant_id=self.request.user.tenant_id)


class StaffViewSet(DestroyMixin, GymScopedViewSet):
    """
    Funcionários: cadastro, acesso, academia e permissões. Filtros: gym_id, status, search.
    Trocar gym_id realoca o funcionário para outra academia do mesmo cliente.
    """

    area = "funcionarios"
    queryset = Staff.objects.filter(deleted_at__isnull=True).select_related("role").order_by("pk")
    serializer_class = StaffSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        search = self.request.query_params.get("search") if self.request else None
        if search:
            people = User.objects.filter(
                Q(full_name__icontains=search) | Q(email__icontains=search), level="personal"
            )
            qs = qs.filter(user_id__in=people.values("pk"))
        return qs

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if getattr(self, "action", None) == "list" and self.request:
            context["users"] = User.objects.in_bulk(
                list(self.get_queryset().values_list("user_id", flat=True))
            )
        return context

    def check_object_permissions(self, request, staff):
        """Um funcionário não altera a si mesmo nem quem tem mais permissões do que ele."""
        super().check_object_permissions(request, staff)
        if self.action == "retrieve" or request.user.level == "admin":
            return
        if staff.user_id == request.user.pk:
            raise PermissionDenied("Você não pode alterar o próprio cadastro de funcionário.")
        if set(staff.permissions or []) - user_permissions(request.user):
            raise PermissionDenied("Este funcionário tem mais permissões do que você.")

    @transaction.atomic
    def perform_destroy(self, staff):
        now = timezone.now()
        staff.status, staff.deleted_at = "inactive", now
        staff.fired_at = staff.fired_at or now
        staff.save()
        User.objects.filter(pk=staff.user_id).update(
            status="inactive", deleted_at=now, token_version=F("token_version") + 1
        )


class DashboardView(APIView):
    """Totais das academias do usuário. Cada bloco só aparece com a permissão de ver a área."""

    def get(self, request):
        gyms, perms = requested_gym_ids(request), user_permissions(request.user)
        people = User.objects.filter(deleted_at__isnull=True, gym_id__in=gyms).aggregate(
            clients=Count("pk", filter=Q(level="client")),
            personals=Count("pk", filter=Q(level="personal")),
        )

        def total(model, permission):
            if permission not in perms:
                return None
            return model.objects.filter(deleted_at__isnull=True, gym_id__in=gyms).count()

        return Response({
            "users": {
                "clients": people["clients"] if "alunos.ver" in perms else None,
                "personals": people["personals"] if "funcionarios.ver" in perms else None,
                "admins": User.objects.filter(
                    tenant_id=request.user.tenant_id, level="admin", status="active", deleted_at__isnull=True
                ).count() if request.user.level == "admin" else None,
            },
            "companies": Company.objects.filter(pk__in=gyms).count(),
            "products": total(Product, "produtos.ver"),
            "modalities": total(Modality, "modalidades.ver"),
        })
