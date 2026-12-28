from django.contrib.auth import get_user_model
from rest_framework import generics, permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView
from firebase_admin import auth as firebase_auth
from drf_spectacular.utils import extend_schema

from .firebase_auth import FirebaseAdminUnavailable, get_firebase_admin_app

from .constants import PERMISSION_CATEGORIES, PERMISSIONS
from .models import RolePermissionConfig, UserCustomPermission
from .permissions import CanManageStaff, IsOwnerOrAdmin, IsRestaurantStaff, IsSuperAdmin
from .serializers import (
    ChangePasswordSerializer,
    CustomerAdminSerializer,
    CustomTokenObtainPairSerializer,
    FirebaseSyncSerializer,
    RolePermissionConfigSerializer,
    StaffCreateSerializer,
    UserCustomPermissionSerializer,
    UserProfileSerializer,
    CurrentUserProfileSerializer,
    UserRegistrationSerializer,
)

User = get_user_model()


class LegacyAuthGoneView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response(
            {'detail': 'This endpoint is retired. Use Firebase Authentication.'},
            status=status.HTTP_410_GONE,
        )

    def post(self, request):
        return Response(
            {'detail': 'This endpoint is retired. Use Firebase Authentication.'},
            status=status.HTTP_410_GONE,
        )


class FirebaseSyncView(APIView):
    """Link a Firebase ID token to the Django profile and return effective permissions."""
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(responses=UserProfileSerializer)
    def get(self, request):
        return Response(UserProfileSerializer(request.user).data)

    @extend_schema(request=FirebaseSyncSerializer, responses=UserProfileSerializer)
    def post(self, request):
        user = request.user
        if not user.firebase_uid:
            uid = getattr(request.auth, "get", lambda *_: None)("uid")
            if uid:
                user.firebase_uid = uid
                user.save(update_fields=["firebase_uid"])
        serializer = FirebaseSyncSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updates = {}
        for field, value in serializer.validated_data.items():
            setattr(user, field, value)
            updates[field] = value
        if updates:
            user.save(update_fields=list(updates))
        return Response(UserProfileSerializer(user).data)


class CustomLoginView(TokenObtainPairView):
    """
    POST /api/v1/auth/login/
    Accepts username or email + password. Returns JWT tokens and user profile.
    """
    serializer_class = CustomTokenObtainPairSerializer


class SuperAdminSetupView(APIView):
    """
    POST /api/v1/auth/superadmin/setup/
    GET  /api/v1/auth/superadmin/setup/
    Idempotent endpoint to check, initialize, or authenticate the Master Super Admin account.
    """
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        super_admin = User.objects.filter(role=User.Role.SUPER_ADMIN).first()
        return Response({
            'has_super_admin': super_admin is not None,
            'default_email': 'superadmin@amberspice.com',
            'default_username': 'superadmin',
            'role': 'super_admin',
            'roleDisplay': 'Super Admin',
            'description': 'Master Admin Manager with whole-system authority over all modules, staff, and settings.'
        })

    def post(self, request):
        username = request.data.get('username', 'superadmin').strip()
        email = request.data.get('email', 'superadmin@amberspice.com').strip()
        password = request.data.get('password', 'SuperAdmin@2026!')
        first_name = request.data.get('first_name', 'Amber Spice')
        last_name = request.data.get('last_name', 'Super Admin')

        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                'email': email,
                'first_name': first_name,
                'last_name': last_name,
                'role': User.Role.SUPER_ADMIN,
                'is_staff': True,
                'is_superuser': True,
            }
        )
        user.email = email
        user.first_name = first_name
        user.last_name = last_name
        user.role = User.Role.SUPER_ADMIN
        user.is_staff = True
        user.is_superuser = True
        user.set_password(password)
        user.save()

        # Ensure RolePermissionConfig for super_admin exists
        RolePermissionConfig.objects.get_or_create(
            role='super_admin',
            defaults={
                'name': 'Super Admin (Master Manager)',
                'description': 'Unrestricted master manager control over all operations, staff, branches, and settings.',
                'permissions': list(PERMISSIONS.keys()),
                'is_customizable': False,
            }
        )

        refresh = RefreshToken.for_user(user)
        return Response({
            'message': 'Super Admin created successfully.' if created else 'Super Admin initialized successfully.',
            'created': created,
            'access': str(refresh.access_token),
            'refresh': str(refresh),
            'user': {
                'id': user.id,
                'uuid': str(user.uuid),
                'username': user.username,
                'email': user.email,
                'fullName': user.get_full_name() or user.username,
                'role': user.role,
                'roleDisplay': user.get_role_display(),
                'isStaff': True,
                'isSuperAdmin': True,
                'permissions': user.all_permissions,
            }
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class RegisterView(generics.CreateAPIView):
    """
    POST /api/v1/auth/register/
    Customer registration. Returns tokens and user data on success.
    """
    queryset = User.objects.all()
    serializer_class = UserRegistrationSerializer
    permission_classes = [permissions.AllowAny]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        # Generate JWT tokens immediately upon registration
        refresh = RefreshToken.for_user(user)
        user_data = UserProfileSerializer(user).data

        return Response({
            'message': 'Account registered successfully.',
            'access': str(refresh.access_token),
            'refresh': str(refresh),
            'user': user_data,
        }, status=status.HTTP_201_CREATED)


class CurrentUserView(APIView):
    """
    GET /api/v1/auth/me/
    PATCH /api/v1/auth/me/
    Retrieves and updates currently authenticated user's profile and permissions.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        serializer = UserProfileSerializer(request.user)
        return Response(serializer.data)

    @extend_schema(request=CurrentUserProfileSerializer, responses=UserProfileSerializer)
    def patch(self, request):
        serializer = CurrentUserProfileSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class ChangePasswordView(APIView):
    """
    POST /api/v1/auth/change-password/
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data['new_password'])
        request.user.save()
        return Response({'message': 'Password changed successfully.'}, status=status.HTTP_200_OK)


class LogoutView(APIView):
    """
    POST /api/v1/auth/logout/
    Blacklists the provided refresh token.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        try:
            refresh_token = request.data.get('refresh')
            if not refresh_token:
                return Response({'error': 'Refresh token is required.'}, status=status.HTTP_400_BAD_REQUEST)
            token = RefreshToken(refresh_token)
            token.blacklist()
            return Response({'message': 'Logged out successfully.'}, status=status.HTTP_200_OK)
        except Exception:
            # If token blacklisting is not configured or token is expired, return success for client cleanup
            return Response({'message': 'Session ended.'}, status=status.HTTP_200_OK)


class RolePermissionConfigViewSet(viewsets.ModelViewSet):
    """
    Configurable Role Permissions API.
    GET /api/v1/auth/roles-config/
    PATCH /api/v1/auth/roles-config/<id>/
    Allows Owner/Admin to inspect and configure permissions per role.
    """
    queryset = RolePermissionConfig.objects.all()
    serializer_class = RolePermissionConfigSerializer
    permission_classes = [IsOwnerOrAdmin]

    @action(detail=False, methods=['get'])
    def catalog(self, request):
        """
        Returns the entire catalog of available permissions and categories.
        """
        return Response({
            'permissions': PERMISSIONS,
            'categories': PERMISSION_CATEGORIES,
        })


class StaffViewSet(viewsets.ModelViewSet):
    """
    Staff management viewset.
    Accessible by Owner/Admin and Manager.
    """
    queryset = User.objects.exclude(role=User.Role.CUSTOMER)
    permission_classes = [CanManageStaff]
    filterset_fields = ['role', 'is_active']
    search_fields = ['username', 'first_name', 'last_name', 'email', 'phone']

    def get_serializer_class(self):
        if self.action == 'create':
            return StaffCreateSerializer
        return UserProfileSerializer

    def perform_update(self, serializer):
        user = serializer.instance
        firebase_changes = {}
        if 'email' in serializer.validated_data:
            firebase_changes['email'] = serializer.validated_data['email']
        if 'is_active' in serializer.validated_data:
            firebase_changes['disabled'] = not serializer.validated_data['is_active']

        if firebase_changes and user.firebase_uid:
            try:
                firebase_app = get_firebase_admin_app()
                firebase_auth.update_user(user.firebase_uid, app=firebase_app, **firebase_changes)
            except FirebaseAdminUnavailable:
                raise
            except Exception as exc:
                raise serializers.ValidationError(
                    {'firebase': f'Firebase account update failed: {exc}'}
                ) from exc

        serializer.save()

    def perform_destroy(self, instance):
        if instance.firebase_uid:
            try:
                firebase_app = get_firebase_admin_app()
                firebase_auth.delete_user(instance.firebase_uid, app=firebase_app)
            except firebase_auth.UserNotFoundError:
                pass
            except FirebaseAdminUnavailable:
                raise
            except Exception as exc:
                raise serializers.ValidationError(
                    {'firebase': f'Firebase account deletion failed: {exc}'}
                ) from exc
        instance.delete()

    @action(detail=True, methods=['get', 'patch'], permission_classes=[IsOwnerOrAdmin])
    def permissions(self, request, pk=None):
        """
        GET/PATCH /api/v1/auth/staff/<id>/permissions/
        Customize granted/revoked permissions for a specific staff user.
        """
        staff_user = self.get_object()
        custom_perm, _ = UserCustomPermission.objects.get_or_create(user=staff_user)

        if request.method == 'GET':
            return Response({
                'userId': staff_user.id,
                'username': staff_user.username,
                'role': staff_user.role,
                'rolePermissions': RolePermissionConfig.get_role_permissions(staff_user.role),
                'grantedPermissions': custom_perm.granted_permissions,
                'revokedPermissions': custom_perm.revoked_permissions,
                'effectivePermissions': staff_user.all_permissions,
            })

        # PATCH update
        granted = request.data.get('granted_permissions', custom_perm.granted_permissions)
        revoked = request.data.get('revoked_permissions', custom_perm.revoked_permissions)
        custom_perm.granted_permissions = granted
        custom_perm.revoked_permissions = revoked
        custom_perm.save()

        return Response({
            'message': f"Updated permissions for {staff_user.username}.",
            'effectivePermissions': staff_user.all_permissions,
        })


class CustomerListView(generics.ListAPIView):
    """
    GET /api/v1/auth/customers/
    List of registered customers with total orders and spending.
    """
    serializer_class = CustomerAdminSerializer
    permission_classes = [IsRestaurantStaff]

    def get_queryset(self):
        return User.objects.filter(role=User.Role.CUSTOMER).prefetch_related('orders')
