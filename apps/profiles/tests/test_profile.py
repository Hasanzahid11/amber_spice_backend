from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient, APITestCase
from unittest.mock import patch, Mock
from drf_spectacular.generators import SchemaGenerator

from apps.profiles.models import UserProfile, UserPreferences

User = get_user_model()


class ProfileGoldStandardTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='dublin_customer',
            email='dublin@example.com',
            password='Password123!',
            first_name='Dublin',
            last_name='Eater',
            role=User.Role.CUSTOMER
        )
        self.client.force_authenticate(user=self.user)

    def test_profile_auto_created_by_signals(self):
        self.assertTrue(UserProfile.objects.filter(user=self.user).exists())
        self.assertTrue(UserPreferences.objects.filter(user=self.user).exists())

    def test_get_current_user_profile(self):
        url = reverse('profile_me')
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['username'], 'dublin_customer')
        self.assertEqual(response.data['loyalty_tier'], 'bronze')
        self.assertIn('completionPercentage', response.data)

    def test_update_profile_and_user_fields(self):
        url = reverse('profile_me')
        payload = {
            'name': 'Sarah Connor',
            'phone': '+353871234567',
            'bio': 'Lover of spicy Indian curries in Dublin',
            'default_delivery_instructions': 'Leave at gate code 1234',
        }
        response = self.client.patch(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.get_full_name(), 'Sarah Connor')
        self.assertEqual(self.user.email, 'dublin@example.com')
        self.assertEqual(self.user.phone, '+353871234567')
        self.assertEqual(self.user.profile.bio, 'Lover of spicy Indian curries in Dublin')

    def test_update_preferences(self):
        url = reverse('profile_preferences')
        payload = {
            'is_halal_only': True,
            'is_vegetarian': True,
            'spice_tolerance': 'hot',
            'include_plastic_cutlery': False,
        }
        response = self.client.patch(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.preferences.refresh_from_db()
        self.assertTrue(self.user.preferences.is_halal_only)
        self.assertTrue(self.user.preferences.is_vegetarian)
        self.assertEqual(self.user.preferences.spice_tolerance, 'hot')

    def test_checkout_details_survive_a_fresh_authenticated_read(self):
        profile_url = reverse('profile_me')
        update = self.client.patch(profile_url, {
            'name': 'Saved Customer', 'phone': '+353871112222',
            'default_delivery_instructions': 'Call on arrival',
        }, format='json')
        self.assertEqual(update.status_code, status.HTTP_200_OK)
        address = self.client.post(reverse('user-address-list'), {
            'label': 'home', 'address_line1': '12 Saved Street', 'address_line2': 'Flat 2',
            'city': 'Carlow', 'county_or_state': 'Co. Carlow', 'postal_code': 'R93 TEST',
            'delivery_instructions': 'Ring the buzzer', 'is_default': True,
        }, format='json')
        self.assertEqual(address.status_code, status.HTTP_201_CREATED)

        # A fresh client represents a page reload without browser form state.
        fresh_client = APIClient()
        fresh_client.force_authenticate(user=self.user)
        reloaded = fresh_client.get(profile_url)
        self.assertEqual(reloaded.status_code, status.HTTP_200_OK)
        self.assertEqual(reloaded.data['fullName'], 'Saved Customer')
        self.assertEqual(reloaded.data['phone'], '+353871112222')
        self.assertEqual(reloaded.data['email'], 'dublin@example.com')
        self.assertEqual(reloaded.data['defaultAddress']['id'], address.data['id'])
        self.assertEqual(reloaded.data['defaultAddress']['postal_code'], 'R93 TEST')
        self.assertEqual(reloaded.data['defaultAddress']['delivery_instructions'], 'Ring the buzzer')

        other_user = User.objects.create_user(username='other_checkout', password='Password123!')
        fresh_client.force_authenticate(user=other_user)
        other_profile = fresh_client.get(profile_url)
        self.assertIsNone(other_profile.data['defaultAddress'])
        self.assertNotEqual(other_profile.data['fullName'], 'Saved Customer')

    def test_checkout_profile_schema_exposes_properties_and_authentication(self):
        schema = SchemaGenerator().get_schema(public=True)
        profile_path = schema['paths']['/api/v1/profiles/me/']
        self.assertTrue(profile_path['get']['security'])
        self.assertIn('requestBody', profile_path['patch'])
        profile_schema = schema['components']['schemas']['CustomerProfile']
        self.assertIn('defaultAddress', profile_schema['properties'])
        self.assertIn('UserAddress', str(profile_schema['properties']['defaultAddress']))
        self.assertEqual(profile_schema['properties']['savedAddresses']['type'], 'array')
        address_paths = schema['paths']['/api/v1/profiles/addresses/']
        self.assertTrue(address_paths['post']['security'])
        self.assertIn('requestBody', address_paths['post'])
        self.assertIn('patch', schema['paths']['/api/v1/profiles/addresses/{id}/'])
        self.assertIn('delete', schema['paths']['/api/v1/profiles/addresses/{id}/'])
        self.assertIn('/api/v1/profiles/addresses/', schema['paths'])

    def test_email_cannot_change_through_profile_edits(self):
        for route in ('profile_me', 'auth_me'):
            response = self.client.patch(reverse(route), {'email': 'new@example.com'}, format='json')
            self.assertEqual(response.status_code, 400)
            self.user.refresh_from_db()
            self.assertEqual(self.user.email, 'dublin@example.com')

    @patch('apps.accounts.firebase_auth.get_firebase_app')
    @patch('apps.accounts.firebase_auth.firebase_auth.verify_id_token')
    @patch('apps.accounts.firebase_auth.firebase_auth.get_user')
    def test_firebase_email_sync_preserves_identity(self, get_user, verify, get_app):
        self.user.firebase_uid = 'existing-uid'
        self.user.save(update_fields=['firebase_uid'])
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer test-token')
        verify.return_value = {'uid': self.user.firebase_uid, 'email': 'new@example.com'}
        record = Mock(email='new@example.com', email_verified=False, disabled=False)
        get_user.return_value = record
        self.assertEqual(client.get(reverse('auth_me')).status_code, 401)
        record.email_verified = True
        synced = client.get(reverse('auth_me'))
        self.assertEqual(synced.status_code, 200)
        self.assertEqual(synced.data['id'], self.user.pk)
        self.assertEqual(synced.data['email'], 'new@example.com')
        get_user.reset_mock()
        self.assertEqual(client.get(reverse('profile_me')).data['email'], 'new@example.com')
        get_user.assert_not_called()

        verify.return_value['email'] = 'dublin@example.com'
        self.assertEqual(client.get(reverse('auth_me')).status_code, 401)
        User.objects.create_user(username='other', email='taken@example.com')
        verify.return_value['email'] = record.email = 'taken@example.com'
        self.assertEqual(client.get(reverse('auth_me')).status_code, 401)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'new@example.com')
