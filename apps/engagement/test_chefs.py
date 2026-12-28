from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APITestCase

from apps.accounts.models import RolePermissionConfig


class ChefProfileTests(APITestCase):
    url = '/api/v1/content/chefs/'

    def setUp(self):
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.enterContext(self.settings(MEDIA_ROOT=media.name))
        RolePermissionConfig.objects.create(role='manager', permissions=['settings:manage'])
        self.manager = get_user_model().objects.create_user(
            username='editor', email='editor@example.com', role='manager')
        self.client.force_authenticate(user=self.manager)

    def profile(self, fmt='PNG'):
        photo = BytesIO()
        Image.new('RGB', (4, 4)).save(photo, fmt)
        return dict(name='Test chef', designation='Chef', description='Test biography',
                    image=SimpleUploadedFile('test.png', photo.getvalue(), content_type='image/png'))

    def test_draft_publish_edit_and_hide(self):
        created = self.client.post(self.url, self.profile(), format='multipart')
        self.assertEqual(created.status_code, 201, created.data)
        detail = f"{self.url}{created.data['id']}/"
        self.assertEqual(self.client.get(self.url).data['results'][0]['name'], 'Test chef')
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertEqual(self.client.get(self.url).data['results'], [])
        self.client.force_authenticate(user=self.manager)
        result = self.client.patch(detail, {'is_active': 'true', 'specialties': 'Grill'}, format='multipart')
        self.assertEqual(result.status_code, 200, result.data)
        self.client.force_authenticate(user=None)
        saved = self.client.get(self.url).data['results'][0]
        self.assertEqual(saved['image'], created.data['image'])
        self.assertEqual(saved['specialties'], 'Grill')
        self.client.force_authenticate(user=self.manager)
        self.assertEqual(self.client.patch(detail, {'is_active': False}, format='json').status_code, 200)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).data['results'], [])
        self.client.force_authenticate(user=self.manager)
        self.assertEqual(self.client.delete(detail).status_code, 204)

    def test_reject_unsupported_format_and_unauthorized_creation(self):
        self.assertEqual(self.client.post(self.url, self.profile('GIF'), format='multipart').status_code, 400)
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.post(self.url, self.profile(), format='multipart').status_code, [401, 403])
        customer = get_user_model().objects.create_user(username='guest', email='guest@example.com', role='customer')
        self.client.force_authenticate(user=customer)
        self.assertEqual(self.client.post(self.url, self.profile(), format='multipart').status_code, 403)
