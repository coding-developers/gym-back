"""Área do aluno: cada um vê só o que é seu. Observações internas da equipe não aparecem."""
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from company.models import Company
from core.access import IsStudent
from financial.application.billing import discount_amount
from financial.models import GatewayAccount, Payment, Sale
from financial.serializers import PaymentSerializer, SaleItemSerializer
from modalities.models import ClassGroup, Modality

from .models import User
from .serializers import GraduationSerializer

CONTACT = (
    "phone_number", "zip_code", "street", "number", "complement", "district", "city", "state",
    "emergency_contact_name", "emergency_contact_phone",
)


class MyDataSerializer(serializers.ModelSerializer):
    """O aluno muda contato e endereço; o resto é com a academia."""

    class Meta:
        model = User
        fields = (
            "full_name", "email", "username", "document", "date_of_birth", "avatar_url", "guardian_name",
            "health_notes", "day_of_payment", *CONTACT,
        )
        read_only_fields = tuple(f for f in fields if f not in CONTACT)


class MyDataView(APIView):
    """Dados, academia, matrículas com turma e o histórico de faixas do aluno."""

    permission_classes = [IsStudent]

    def get(self, request):
        user = request.user
        gym = Company.objects.filter(pk=user.gym_id, deleted_at__isnull=True).first()
        enrollments = list(user.user_modalities.exclude(status="cancelled").prefetch_related("graduations"))
        modalities = Modality.objects.in_bulk({e.modality_id for e in enrollments})
        groups = ClassGroup.objects.filter(deleted_at__isnull=True, status="active").in_bulk(
            {e.class_group_id for e in enrollments} - {None})
        teachers = User.objects.in_bulk({g.teacher_id for g in groups.values()} - {None})
        return Response({
            **MyDataSerializer(user).data,
            "gym": gym and {f: getattr(gym, f) for f in ("name", "logo", "phone_number", "email", "street", "number", "city", "state")},
            "online_payment": GatewayAccount.objects.filter(gym_id=user.gym_id).exists(),
            "enrollments": [
                self.describe(e, modalities.get(e.modality_id), groups.get(e.class_group_id), teachers)
                for e in enrollments
            ],
        })

    @staticmethod
    def describe(enrollment, modality, group, teachers):
        price = modality.price if modality else None
        if price is not None:
            price -= discount_amount(price, enrollment.discount_type, enrollment.discount_value)
        teacher = teachers.get(group.teacher_id) if group else None
        return {
            "id": enrollment.pk, "modality": modality.name if modality else "Modalidade", "status": enrollment.status,
            "graduation": enrollment.graduation, "start_date": enrollment.start_date, "price": price,
            "group": group and {
                "name": group.name, "weekdays": group.weekdays, "start_time": group.start_time,
                "end_time": group.end_time, "teacher": teacher and teacher.full_name,
            },
            "graduations": GraduationSerializer(enrollment.graduations.all(), many=True).data,
        }

    def patch(self, request):
        data = MyDataSerializer(request.user, data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        data.save()
        return self.get(request)


class MyPaymentsView(APIView):
    """Cobranças do aluno, da mais nova para a mais antiga."""

    permission_classes = [IsStudent]

    def get(self, request):
        rows = Payment.objects.filter(user_id=request.user.pk).exclude(status="cancelled").prefetch_related("checkouts")
        fields = ("id", "description", "amount", "discount", "status", "due_date", "paid_at", "payment_method")
        context = {"request": request, "people": {}}
        return Response([
            # started: já abriu a página de pagamento, então vale oferecer a conferência
            {**{f: row[f] for f in fields}, "started": bool(payment.checkouts.all())}
            for payment, row in zip(rows, PaymentSerializer(rows, many=True, context=context).data)
        ])


class MyPurchasesView(APIView):
    """O que o aluno consumiu na academia."""

    permission_classes = [IsStudent]

    def get(self, request):
        rows = Sale.objects.filter(customer_id=request.user.pk).exclude(status="cancelled").prefetch_related("items")
        return Response([{
            "id": s.pk, "created_at": s.created_at, "status": s.status, "total": s.total,
            "items": SaleItemSerializer(s.items.all(), many=True).data,
        } for s in rows])
