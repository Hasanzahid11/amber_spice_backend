from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView
from .recovery import RecoveryRequestView, RecoveryVerifyView, RecoveryConfirmView

from .views import (
    ChangePasswordView,
    CurrentUserView,
    CustomerListView,
    CustomLoginView,
    LogoutView,
    RegisterView,
    RolePermissionConfigViewSet,
    StaffViewSet,
    SuperAdminSetupView,
    FirebaseSyncView,
    LegacyAuthGoneView,
)

router = DefaultRouter()
router.register('staff', StaffViewSet, basename='staff-management')
router.register('roles-config', RolePermissionConfigViewSet, basename='roles-config')

urlpatterns = [
    path('firebase/sync/', FirebaseSyncView.as_view(), name='firebase-sync'),
    path('password-recovery/request/', LegacyAuthGoneView.as_view(), name='recovery-request'),
    path('password-recovery/verify/', LegacyAuthGoneView.as_view(), name='recovery-verify'),
    path('password-recovery/confirm/', LegacyAuthGoneView.as_view(), name='recovery-confirm'),
    # Authentication endpoints
    path('register/', LegacyAuthGoneView.as_view(), name='auth_register'),
    path('login/', LegacyAuthGoneView.as_view(), name='auth_login'),
    path('superadmin/setup/', LegacyAuthGoneView.as_view(), name='superadmin_setup'),
    path('token/refresh/', LegacyAuthGoneView.as_view(), name='token_refresh'),
    path('logout/', LegacyAuthGoneView.as_view(), name='auth_logout'),

    # Profile & Password management
    path('me/', CurrentUserView.as_view(), name='auth_me'),
    path('change-password/', LegacyAuthGoneView.as_view(), name='auth_change_password'),

    # Customer directory
    path('customers/', CustomerListView.as_view(), name='customer_list'),

    # ViewSets (staff management, roles-config)
    path('', include(router.urls)),
]
