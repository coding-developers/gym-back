from django.db.models import Count, IntegerField, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from company.models import Company
from gym.models import User

from .access import CENTRAL
from .models import Tenant
from .serializers import AdminSerializer, TenantSerializer


class IsPlatform(BasePermission):
    message = "Apenas a administração da plataforma pode fazer isso."

    def has_permission(self, request, view):
        return getattr(request.user, "level", None) == "platform"


class BrandView(APIView):
    """Marca do cliente do endereço (X-Tenant), para a tela de login. Não exige sessão."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        slug = request.headers.get("X-Tenant")
        if not slug or slug == CENTRAL:
            return Response(None)
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            raise NotFound("Endereço não encontrado.")
        return Response(brand_of(tenant))


def brand_of(tenant):
    return {f: getattr(tenant, f) for f in ("name", "slug", "logo", "accent", "status")}


def total(queryset):
    counted = (
        queryset.filter(tenant_id=OuterRef("pk"), deleted_at__isnull=True)
        .order_by().values("tenant_id").annotate(total=Count("pk")).values("total")
    )
    return Coalesce(Subquery(counted, output_field=IntegerField()), 0)


class TenantViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin, viewsets.GenericViewSet,
):
    """
    Clientes da plataforma. A central vê totais, nunca os dados dos alunos. Não há exclusão:
    suspender bloqueia o acesso na hora e guarda tudo.
    """

    permission_classes = [IsPlatform]
    serializer_class = TenantSerializer
    queryset = Tenant.objects.all()

    def get_queryset(self):
        return Tenant.objects.annotate(
            gyms=total(Company.objects.all()),
            students=total(User.objects.filter(level="client", status="active")),
        ).order_by("name", "pk")

    @action(detail=True, methods=["post"], serializer_class=AdminSerializer)
    def admins(self, request, pk=None):
        serializer = AdminSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(tenant_id=self.get_object().pk)
        return Response(serializer.data, status=201)

    @action(
        detail=True, methods=["patch"], url_path=r"admins/(?P<user_id>\d+)", serializer_class=AdminSerializer
    )
    def edit_admin(self, request, pk=None, user_id=None):
        admin = get_object_or_404(
            User, pk=user_id, tenant_id=self.get_object().pk, level="admin", deleted_at__isnull=True
        )
        serializer = AdminSerializer(admin, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
