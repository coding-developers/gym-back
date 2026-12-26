from rest_framework.exceptions import ValidationError

from core.access import GymScopedViewSet
from core.renderers import DestroyMixin
from gym.models import UserModality

from .models import Modality
from .serializers import ModalitySerializer, group_context


class ModalityViewSet(DestroyMixin, GymScopedViewSet):
    """Modalidades (lutas): preço, dias, turmas, professores e vagas. Filtros: gym_id, status."""

    area = "modalidades"
    queryset = (
        Modality.objects.filter(deleted_at__isnull=True)
        .prefetch_related("class_groups").order_by("name", "pk")
    )
    serializer_class = ModalitySerializer

    def get_serializer(self, *args, **kwargs):
        if kwargs.get("many"):
            kwargs["context"] = {**self.get_serializer_context(), **group_context(args[0])}
        return super().get_serializer(*args, **kwargs)

    def perform_destroy(self, instance):
        if UserModality.objects.filter(
            modality_id=instance.pk, status__in=("active", "paused")
        ).exists():
            raise ValidationError(
                {"detail": "Há alunos matriculados. Cancele as matrículas ou inative a modalidade."}
            )
        super().perform_destroy(instance)
