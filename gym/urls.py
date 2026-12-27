from rest_framework.routers import DefaultRouter

from .views import EnrollmentViewSet, StudentViewSet, UserViewSet

router = DefaultRouter()
router.register(r"users", UserViewSet, basename="user")
router.register(r"students", StudentViewSet, basename="student")
router.register(r"enrollments", EnrollmentViewSet, basename="enrollment")

urlpatterns = router.urls
