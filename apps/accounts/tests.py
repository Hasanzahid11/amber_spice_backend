from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from unittest.mock import patch

from apps.accounts.constants import DEFAULT_ROLE_PERMISSIONS
from apps.accounts.models import RolePermissionConfig
from apps.accounts.serializers import StaffCreateSerializer
from apps.menu.models import Category, Dish

User = get_user_model()


class AuthAndRBACGoldStandardTests(APITestCase):
    def setUp(self):
        # Setup role permission configurations
        for role_key, perms in DEFAULT_ROLE_PERMISSIONS.items():
            RolePermissionConfig.objects.get_or_create(
                role=role_key,
                defaults={'name': role_key.title(), 'permissions': perms}
            )

        # 1. Admin/Owner
        self.admin_user = User.objects.create_superuser(
            username='owner_admin',
            email='owner@restaurant.com',
            password='password123',
            role=User.Role.ADMIN
        )

        # 2. Manager
        self.manager_user = User.objects.create_user(
            username='manager_user',
            email='manager@restaurant.com',
            password='password123',
            role=User.Role.MANAGER
        )

        # 3. Kitchen Staff
        self.kitchen_user = User.objects.create_user(
            username='chef_user',
            email='chef@restaurant.com',
            password='password123',
            role=User.Role.KITCHEN_STAFF
        )

        # 4. Delivery Staff
        self.delivery_user = User.objects.create_user(
            username='driver_user',
            email='driver@restaurant.com',
            password='password123',
            role=User.Role.DELIVERY_STAFF
        )

        # 5. Cashier / Front Staff
        self.cashier_user = User.objects.create_user(
            username='cashier_user',
            email='cashier@restaurant.com',
            password='password123',
            role=User.Role.CASHIER_FRONT
        )

        # 6. Customer
        self.customer_user = User.objects.create_user(
            username='customer_jane',
            email='jane@example.com',
            password='password123',
            role=User.Role.CUSTOMER
        )

        # Sample Category & Dish
        self.category = Category.objects.create(name='Main Course', slug='main-course')
        self.dish = Dish.objects.create(
            category=self.category,
            name='Chicken Tikka Masala',
            price=15.00,
            is_available=True
        )

    def test_password_registration_is_retired(self):
        response = self.client.post(reverse('auth_register'), {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_410_GONE)
        self.assertIn('Firebase', response.data['detail'])

    def test_password_login_is_retired(self):
        response = self.client.post(reverse('auth_login'), {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_410_GONE)
        self.assertIn('Firebase', response.data['detail'])

    def test_user_permissions_resolution(self):
        # Kitchen Staff
        self.assertTrue(self.kitchen_user.has_restaurant_permission('kitchen:view_orders'))
        self.assertTrue(self.kitchen_user.has_restaurant_permission('menu:toggle_availability'))
        self.assertFalse(self.kitchen_user.has_restaurant_permission('reports:view'))
        self.assertFalse(self.kitchen_user.has_restaurant_permission('inventory:manage'))

        # Delivery Staff
        self.assertTrue(self.delivery_user.has_restaurant_permission('deliveries:view_assigned'))
        self.assertFalse(self.delivery_user.has_restaurant_permission('kitchen:view_orders'))
        self.assertFalse(self.delivery_user.has_restaurant_permission('reports:view'))

        # Manager
        self.assertTrue(self.manager_user.has_restaurant_permission('reports:view'))
        self.assertTrue(self.manager_user.has_restaurant_permission('inventory:manage'))
        self.assertTrue(self.manager_user.has_restaurant_permission('staff:manage'))

        # Admin / Owner has full access
        self.assertTrue(self.admin_user.has_restaurant_permission('settings:manage'))
        self.assertTrue(self.admin_user.has_restaurant_permission('reports:view'))

    def test_kitchen_staff_can_toggle_dish_availability(self):
        self.client.force_authenticate(user=self.kitchen_user)
        url = f"/api/v1/menu/dishes/{self.dish.id}/toggle-availability/"

        # Toggle to unavailable
        res = self.client.patch(url, {'is_available': False}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.dish.refresh_from_db()
        self.assertFalse(self.dish.is_available)

    def test_customer_cannot_access_analytics_or_inventory(self):
        self.client.force_authenticate(user=self.customer_user)

        res_analytics = self.client.get('/api/v1/analytics/summary/')
        self.assertEqual(res_analytics.status_code, status.HTTP_403_FORBIDDEN)

        res_inventory = self.client.get('/api/v1/inventory/items/')
        self.assertEqual(res_inventory.status_code, status.HTTP_403_FORBIDDEN)

    def test_manager_can_access_analytics(self):
        self.client.force_authenticate(user=self.manager_user)
        res = self.client.get('/api/v1/analytics/summary/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn('totalRevenue', res.data)

    def test_admin_can_configure_role_permissions(self):
        self.client.force_authenticate(user=self.admin_user)
        config = RolePermissionConfig.objects.get(role='kitchen_staff')
        url = f"/api/v1/auth/roles-config/{config.id}/"

        new_perms = ['kitchen:view_orders', 'kitchen:update_status', 'menu:toggle_availability', 'menu:view']
        res = self.client.patch(url, {'permissions': new_perms}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        config.refresh_from_db()
        self.assertIn('menu:view', config.permissions)


class FirebaseAccountRoleBoundaryTests(APITestCase):
    def setUp(self):
        firebase_app = patch('apps.accounts.firebase_auth.get_firebase_app')
        firebase_app.start()
        self.addCleanup(firebase_app.stop)
        self.sync_url = '/api/v1/auth/firebase/sync/'
        self.client.credentials(HTTP_AUTHORIZATION='Bearer test-firebase-token')

    @patch('apps.accounts.firebase_auth.logger.exception')
    @patch('apps.accounts.firebase_auth.get_firebase_app', side_effect=ValueError('invalid credentials'))
    def test_unavailable_firebase_credentials_return_service_unavailable(self, get_app, log_exception):
        response = self.client.post(self.sync_url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data['detail'].code, 'firebase_admin_unavailable')
        get_app.assert_called_once()
        log_exception.assert_called_once()

    @patch('apps.accounts.firebase_auth.firebase_auth.verify_id_token')
    def test_new_verified_firebase_account_is_created_as_customer(self, verify_id_token):
        verify_id_token.return_value = {
            'uid': 'new-customer-uid',
            'email': 'new-customer@example.com',
            'email_verified': True,
            'name': 'New Customer',
        }

        response = self.client.post(self.sync_url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        user = User.objects.get(firebase_uid='new-customer-uid')
        self.assertEqual(user.role, User.Role.CUSTOMER)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    @patch('apps.accounts.firebase_auth.firebase_auth.verify_id_token')
    def test_customer_signup_cannot_claim_existing_staff_email(self, verify_id_token):
        staff_user = User.objects.create_user(
            username='existing_manager',
            email='staff@example.com',
            password='unused',
            role=User.Role.SUPER_ADMIN,
            is_staff=True,
        )
        verify_id_token.return_value = {
            'uid': 'unprovisioned-staff-uid',
            'email': staff_user.email,
            'email_verified': True,
        }

        response = self.client.post(self.sync_url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        staff_user.refresh_from_db()
        self.assertIsNone(staff_user.firebase_uid)

    @patch('apps.accounts.firebase_auth.firebase_auth.verify_id_token')
    def test_verified_email_cannot_replace_existing_firebase_link(self, verify_id_token):
        customer = User.objects.create_user(
            username='linked_customer', email='linked@example.com',
            firebase_uid='original-uid', role=User.Role.CUSTOMER,
        )
        verify_id_token.return_value = {
            'uid': 'different-uid', 'email': customer.email, 'email_verified': True,
        }

        response = self.client.post(self.sync_url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        customer.refresh_from_db()
        self.assertEqual(customer.firebase_uid, 'original-uid')

    @patch('apps.accounts.firebase_auth.firebase_auth.verify_id_token', side_effect=ValueError('bad token'))
    def test_invalid_token_returns_bearer_authentication_challenge(self, verify_id_token):
        response = self.client.post(self.sync_url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response['WWW-Authenticate'], 'Bearer')

    @patch('apps.accounts.firebase_auth.firebase_auth.verify_id_token')
    def test_admin_provisioned_staff_uid_keeps_its_assigned_role(self, verify_id_token):
        staff_user = User.objects.create_user(
            username='provisioned_chef',
            email='chef@example.com',
            password='unused',
            role=User.Role.CHEF,
            firebase_uid='admin-created-chef-uid',
            is_staff=True,
        )
        verify_id_token.return_value = {
            'uid': staff_user.firebase_uid,
            'email': staff_user.email,
            'email_verified': True,
        }

        response = self.client.post(self.sync_url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['role'], User.Role.CHEF)

    def test_admin_staff_creation_cannot_assign_customer_role(self):
        serializer = StaffCreateSerializer(data={
            'username': 'customer_from_admin',
            'email': 'customer@example.com',
            'password': 'StrongPassword123!',
            'role': User.Role.CUSTOMER,
        })

        self.assertFalse(serializer.is_valid())
        self.assertIn('role', serializer.errors)

    @patch('apps.accounts.serializers.get_firebase_admin_app')
    @patch('apps.accounts.serializers.firebase_auth.create_user')
    @patch('apps.accounts.serializers.firebase_auth.get_user_by_email')
    def test_staff_creation_does_not_link_an_existing_firebase_account(
        self, get_user_by_email, create_user, get_admin_app
    ):
        from firebase_admin import auth
        from rest_framework.exceptions import ValidationError

        create_user.side_effect = auth.EmailAlreadyExistsError('Email exists', None, None)
        serializer = StaffCreateSerializer(data={
            'username': 'existing_firebase_user',
            'email': 'existing@example.com',
            'password': 'StrongPassword123!',
            'role': User.Role.CHEF,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        with self.assertRaises(ValidationError):
            serializer.save()

        get_admin_app.assert_called_once()
        get_user_by_email.assert_not_called()
        self.assertFalse(User.objects.filter(email='existing@example.com').exists())
