from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import EntryViewSet, PaymentViewSet, ProductTransactionViewSet, ReportView, SaleViewSet

router = DefaultRouter()
router.register(r"payments", PaymentViewSet, basename="payment")
router.register(r"sales", SaleViewSet, basename="sale")
router.register(r"product-transactions", ProductTransactionViewSet, basename="product-transaction")
router.register(r"entries", EntryViewSet, basename="entry")

urlpatterns = router.urls + [
    path("reports/<str:name>/", ReportView.as_view(), name="reports"),
]
