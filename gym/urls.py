from django.urls import path
from rest_framework.routers import DefaultRouter

from .portal import MyDataView, MyPaymentsView, MyPurchasesView
from .views import EnrollmentViewSet, StudentViewSet, UserViewSet

router = DefaultRouter()
router.register(r"users", UserViewSet, basename="user")
router.register(r"students", StudentViewSet, basename="student")
router.register(r"enrollments", EnrollmentViewSet, basename="enrollment")

urlpatterns = router.urls + [
    path("me/", MyDataView.as_view(), name="my-data"),
    path("me/payments/", MyPaymentsView.as_view(), name="my-payments"),
    path("me/purchases/", MyPurchasesView.as_view(), name="my-purchases"),
]
