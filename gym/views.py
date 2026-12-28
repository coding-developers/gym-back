from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from core.access import GymScopedViewSet, has_perm, requested_gym_ids
from core.renderers import DestroyMixin
from financial.models import Payment

from .enrollments import enroll
from .models import Graduation, User, UserModality
from .serializers import EnrollmentSerializer, GraduateSerializer, GraduationSerializer, UserSerializer


class StudentViewSet(DestroyMixin, GymScopedViewSet):
    """
    Alunos. Filtros: gym_id, status, modality_id, class_group_id, overdue=true e
    search (nome, e-mail, documento ou telefone).
    """

    area = "alunos"
    queryset = User.objects.filter(deleted_at__isnull=True, level="client")
    serializer_class = UserSerializer

    def get_queryset(self):
        late = Payment.objects.filter(
            user_id=OuterRef("pk"), status__in=Payment.OPEN, due_date__lt=timezone.localdate()
        )
        qs = (
            super().get_queryset().annotate(has_late_payment=Exists(late))
            .prefetch_related("user_modalities").order_by("full_name", "pk")
        )
        params = self.request.query_params
        search = params.get("search", "").strip()
        if search:
            digits = "".join(filter(str.isalnum, search))
            query = Q(full_name__icontains=search) | Q(email__icontains=search)
            query |= Q(phone_number__icontains=search)
            if digits:
                query |= Q(document__icontains=digits)
            qs = qs.filter(query)
        for name in ("modality_id", "class_group_id"):
            if params.get(name):
                if not params[name].isdigit():
                    raise ValidationError({name: ["Informe um número."]})
                active = UserModality.objects.filter(
                    user_id=OuterRef("pk"), status="active", **{name: params[name]}
                )
                qs = qs.filter(Exists(active))
        if params.get("overdue") == "true":
            qs = qs.filter(has_late_payment=True)
        return qs

    def perform_create(self, serializer):
        self._reload(serializer, serializer.save())

    def perform_update(self, serializer):
        self._reload(serializer, serializer.save())

    def _reload(self, serializer, user):
        # Devolve matrículas e situação como ficaram no banco
        serializer.instance = StudentViewSet.queryset.annotate(
            has_late_payment=Exists(Payment.objects.filter(
                user_id=OuterRef("pk"), status__in=Payment.OPEN,
                due_date__lt=timezone.localdate(),
            ))
        ).prefetch_related("user_modalities").get(pk=user.pk)

    def perform_destroy(self, instance):
        now = timezone.now()
        instance.user_modalities.exclude(status="cancelled").update(
            status="cancelled", end_date=timezone.localdate()
        )
        User.objects.filter(pk=instance.pk).update(deleted_at=now, status="inactive")


    @action(detail=True, methods=["get"])
    def graduations(self, request, pk=None):
        """Histórico de faixas do aluno, da mais nova para a mais antiga."""
        rows = Graduation.objects.filter(enrollment__user=self.get_object())
        return Response(GraduationSerializer(rows, many=True).data)


class UserViewSet(StudentViewSet):
    """
    Rota antiga usada pelo painel. Lista alunos e, com funcionarios.ver, também os
    funcionários. Só grava alunos: funcionários ficam em /staff/.
    """

    def get_queryset(self):
        reading = getattr(self, "action", None) in ("list", "retrieve")
        fake = getattr(self, "swagger_fake_view", False)
        if reading and not fake and has_perm(self.request.user, "funcionarios.ver"):
            self.queryset = User.objects.filter(
                deleted_at__isnull=True, level__in=("client", "personal")
            )
        return super().get_queryset()


class EnrollmentViewSet(DestroyMixin, GymScopedViewSet):
    """Matrículas: turma, desconto, graduação e trancamento. Filtros: user, modality_id, status."""

    area = "alunos"
    queryset = UserModality.objects.select_related("user").order_by("pk")
    serializer_class = EnrollmentSerializer
    action_permissions = {"create": "alunos.editar", "destroy": "alunos.editar", "graduate": "alunos.ver"}

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return UserModality.objects.none()
        qs = self.queryset.filter(
            user__gym_id__in=requested_gym_ids(self.request), user__deleted_at__isnull=True
        )
        for name in ("user", "modality_id", "class_group_id", "status"):
            value = self.request.query_params.get(name)
            if value:
                if name != "status" and not value.isdigit():
                    raise ValidationError({name: ["Informe um número."]})
                qs = qs.filter(**{name: value})
        return qs

    @action(detail=True, methods=["post"])
    def graduate(self, request, pk=None):
        """Muda a faixa e registra no histórico. Vale alunos.graduar ou alunos.editar."""
        if not (has_perm(request.user, "alunos.graduar") or has_perm(request.user, "alunos.editar")):
            self.permission_denied(request, "Você não tem a permissão alunos.graduar.")
        data = GraduateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        enrollment, values = self.get_object(), data.validated_data
        if enrollment.status == "cancelled":
            raise ValidationError({"graduation": ["Esta matrícula está cancelada."]})
        if enrollment.graduation == values["graduation"]:
            raise ValidationError({"graduation": ["O aluno já está nesta graduação."]})
        enrollment = enroll(
            enrollment.user, enrollment.modality_id, by=request.user, graduation=values["graduation"],
            promotion={"date": values.get("date") or timezone.localdate(), "notes": values.get("notes") or ""},
        )
        return Response(self.get_serializer(enrollment).data)

    def perform_destroy(self, instance):
        instance.status, instance.end_date = "cancelled", timezone.localdate()
        instance.save(update_fields=["status", "end_date"])
