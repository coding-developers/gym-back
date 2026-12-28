from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import BrandView, TenantViewSet

router = DefaultRouter()
router.register("tenants", TenantViewSet, basename="tenant")

urlpatterns = [path("brand/", BrandView.as_view(), name="brand"), path("", include(router.urls))]
