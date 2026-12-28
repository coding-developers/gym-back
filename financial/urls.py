from django.urls import path
from rest_framework.routers import DefaultRouter

from .online_views import CheckoutView, GatewayView, ReviewView, SyncView, WebhookView
from .views import EntryViewSet, PaymentViewSet, ProductTransactionViewSet, ReportView, SaleViewSet

router = DefaultRouter()
router.register(r"payments", PaymentViewSet, basename="payment")
router.register(r"sales", SaleViewSet, basename="sale")
router.register(r"product-transactions", ProductTransactionViewSet, basename="product-transaction")
router.register(r"entries", EntryViewSet, basename="entry")

urlpatterns = router.urls + [
    path("gateway/<int:gym_id>/", GatewayView.as_view(), name="gateway"),
    path("online-payments/review/", ReviewView.as_view(), name="online-review"),
    path("online-payments/review/<int:pk>/", ReviewView.as_view(), name="online-reviewed"),
    path("me/payments/<int:pk>/checkout/", CheckoutView.as_view(), name="my-checkout"),
    path("me/payments/<int:pk>/sync/", SyncView.as_view(), name="my-sync"),
    path("webhooks/mercadopago/<str:reference>/", WebhookView.as_view(), name="mercadopago-webhook"),
    path("reports/<str:name>/", ReportView.as_view(), name="reports"),
]
