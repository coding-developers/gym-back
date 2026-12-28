from core.access import AreaPermission, GymScopedViewSet, IsAdmin, allowed_gym_ids
from core.renderers import DestroyMixin

from .models import Company
from .serializers import CompanySerializer


class CompanyViewSet(DestroyMixin, GymScopedViewSet):
    """Academias do cliente. Só o admin cria e exclui; funcionário vê e edita a sua, se tiver permissão."""

    area = "academias"
    queryset = Company.objects.filter(deleted_at__isnull=True).order_by("name")
    serializer_class = CompanySerializer

    def get_permissions(self):
        return [IsAdmin()] if self.action in ("create", "destroy") else [AreaPermission()]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Company.objects.none()
        return self.queryset.filter(pk__in=allowed_gym_ids(self.request.user))

    def perform_create(self, serializer):
        serializer.save(tenant_id=self.request.user.tenant_id)
