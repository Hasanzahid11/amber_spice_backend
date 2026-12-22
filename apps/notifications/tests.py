from asgiref.sync import async_to_sync
from channels.layers import InMemoryChannelLayer
from channels.testing import WebsocketCommunicator
from django.test import TestCase
from django.test import override_settings
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from unittest.mock import patch
from apps.orders.models import Order, OrderItem
from apps.menu.models import Category, Dish
from config.asgi import application
from .models import Notification
from .broadcaster import broadcast_order_created, broadcast_kitchen_ticket, broadcast_order_status_updated

User = get_user_model()


class NotificationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='admin_test',
            email='admin@test.com',
            password='Password123!',
            role='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.category = Category.objects.create(name='Biryani', slug='biryani', is_active=True)
        self.dish = Dish.objects.create(
            category=self.category,
            name='Chicken Dum Biryani',
            slug='chicken-dum-biryani',
            price='15.00',
            station='biryani',
            is_available=True,
        )
        self.order = Order.objects.create(
            order_number='ORD-TEST-001',
            customer_name='Hasan Test',
            dining_type='delivery',
            total_amount='15.00',
            status='pending',
        )
        OrderItem.objects.create(
            order=self.order,
            dish=self.dish,
            name=self.dish.name,
            quantity=1,
            price=self.dish.price,
            station='biryani',
        )

    def test_broadcast_order_created(self):
        broadcast_order_created(self.order)
        notif = Notification.objects.filter(order=self.order, type='order_created').first()
        self.assertIsNotNone(notif)
        self.assertIn('ORD-TEST-001', notif.title)
        self.assertIn('Hasan Test', notif.message)
        self.assertFalse(notif.is_read)

    def test_broadcast_kitchen_ticket(self):
        broadcast_kitchen_ticket(self.order, action='received')
        notif = Notification.objects.filter(order=self.order, type='kitchen_alert').first()
        self.assertIsNotNone(notif)
        self.assertEqual(notif.target_role, 'kitchen')

    def test_broadcast_order_status_updated(self):
        self.order.status = 'ready'
        self.order.save()
        broadcast_order_status_updated(self.order, actor_name='Chef Rajesh')
        notif = Notification.objects.filter(order=self.order, type='kitchen_ready').first()
        self.assertIsNotNone(notif)
        self.assertIn('READY', notif.title)

    def test_notifications_api_list_and_mark_read(self):
        # Create unread notifications
        Notification.objects.create(
            type='order_created',
            target_role='admin',
            title='Test Alert 1',
            message='Alert 1 message',
            is_read=False,
        )
        Notification.objects.create(
            type='order_created',
            target_role='admin',
            title='Test Alert 2',
            message='Alert 2 message',
            is_read=False,
        )

        self.client.force_authenticate(user=self.admin)
        res = self.client.get('/api/v1/notifications/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data['results']), 2)

        # Mark all read
        mark_res = self.client.post('/api/v1/notifications/mark-all-read/')
        self.assertEqual(mark_res.status_code, 200)
        self.assertEqual(mark_res.data['markedCount'], 2)

        # Verify list with unread=true
        unread_res = self.client.get('/api/v1/notifications/?unread=true')
        self.assertEqual(unread_res.status_code, 200)
        self.assertEqual(len(unread_res.data['results']), 0)

        # Test single mark as read
        single_notif = Notification.objects.create(
            type='order_created',
            target_role='admin',
            title='Test Alert 3',
            message='Alert 3 message',
            is_read=False,
        )
        single_res = self.client.patch(f'/api/v1/notifications/{single_notif.id}/read/')
        self.assertEqual(single_res.status_code, 200)
        self.assertTrue(single_res.data['isRead'])
        single_notif.refresh_from_db()
        self.assertTrue(single_notif.is_read)


class FirebaseWebSocketAuthTests(TestCase):
    @override_settings(
        DEBUG=True,
        ALLOWED_HOSTS=['testserver'],
        CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
    )
    @patch('apps.notifications.consumers.firebase_auth.verify_id_token')
    @patch('apps.notifications.consumers.get_firebase_app')
    def test_kitchen_channel_rejects_delivery_staff_without_kitchen_permission(self, get_app, verify_id_token):
        user = User.objects.create_user(
            username='firebase_rider', email='rider@example.com', password='unused',
            role=User.Role.DELIVERY_STAFF, is_staff=True, firebase_uid='firebase-rider-uid',
        )
        verify_id_token.return_value = {'uid': user.firebase_uid}
        communicator = WebsocketCommunicator(
            application, '/ws/kitchen/?token=firebase-id-token',
            headers=[(b'origin', b'http://testserver')],
        )

        connected, _ = async_to_sync(communicator.connect)()

        self.assertFalse(connected)

    @override_settings(
        DEBUG=True,
        ALLOWED_HOSTS=['testserver'],
        CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
    )
    def test_operations_channel_rejects_missing_token_in_debug(self):
        communicator = WebsocketCommunicator(
            application,
            '/ws/operations/',
            headers=[(b'origin', b'http://testserver')],
        )
        async def connect():
            return await communicator.connect()

        connected, _ = async_to_sync(connect)()

        self.assertFalse(connected)

    @override_settings(
        DEBUG=True,
        ALLOWED_HOSTS=['testserver'],
        CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
    )
    @patch('apps.notifications.consumers.firebase_auth.verify_id_token')
    @patch('apps.notifications.consumers.get_firebase_app')
    def test_operations_channel_accepts_firebase_manager(self, get_app, verify_id_token):
        user = User.objects.create_user(
            username='firebase_manager',
            email='manager@example.com',
            password='unused',
            role=User.Role.MANAGER,
            firebase_uid='firebase-manager-uid',
        )
        verify_id_token.return_value = {'uid': user.firebase_uid}
        communicator = WebsocketCommunicator(
            application,
            '/ws/operations/?token=firebase-id-token',
            headers=[(b'origin', b'http://testserver')],
        )

        async def connect_and_receive():
            connected, close_code = await communicator.connect()
            event = await communicator.receive_json_from() if connected else None
            if connected:
                await communicator.disconnect()
            return connected, close_code, event

        connected, close_code, event = async_to_sync(connect_and_receive)()
        self.assertTrue(connected, f'WebSocket closed with code {close_code}')
        self.assertEqual(event['user'], user.username)
        self.assertEqual(event['role'], User.Role.MANAGER)

    @override_settings(
        DEBUG=True,
        ALLOWED_HOSTS=['testserver'],
        CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}},
    )
    @patch('apps.notifications.consumers.firebase_auth.verify_id_token')
    @patch('apps.notifications.consumers.get_firebase_app')
    def test_kitchen_channel_rejects_customer(self, get_app, verify_id_token):
        user = User.objects.create_user(
            username='firebase_customer',
            email='customer@example.com',
            password='unused',
            role=User.Role.CUSTOMER,
            firebase_uid='firebase-customer-uid',
        )
        verify_id_token.return_value = {'uid': user.firebase_uid}
        communicator = WebsocketCommunicator(
            application,
            '/ws/kitchen/?token=firebase-id-token',
            headers=[(b'origin', b'http://testserver')],
        )

        async def connect():
            return await communicator.connect()

        connected, _ = async_to_sync(connect)()

        self.assertFalse(connected)


class CustomerInboxTests(TestCase):
    url = '/api/v1/notifications/'

    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(username='buyer', email='buyer@example.com', role='customer')
        self.order = Order.objects.create(
            order_number='ORD-INBOX', customer=self.owner, customer_name='Buyer',
            dining_type='delivery', total_amount='15.00', status='pending',
        )
        self.client.force_authenticate(self.owner)

    def test_order_delivery_and_message_updates_survive_reload(self):
        from uuid import uuid4
        from apps.orders.models import OrderEvent, DeliveryEvent, DeliveryMessage

        OrderEvent.objects.create(order=self.order, status='ready')
        arrival = DeliveryEvent.objects.create(order=self.order, action='arrived')
        arrival.save()
        for role in ('rider', 'customer'):
            DeliveryMessage.objects.create(order=self.order, sender_role=role, sender_name=role,
                                           body='private conversation', client_message_id=uuid4())
        DeliveryEvent.objects.create(order=self.order, action='cash_collected')
        inbox = self.url + '?audience=customer'
        page = self.client.get(inbox).json()
        self.assertEqual(page['unreadCount'], 4)
        self.assertEqual([item['data']['event'] for item in page['results']],
                         ['cash_collected', 'message', 'arrived', 'ready'])
        self.assertNotIn('private conversation', str(page))
        item = page['results'][2]
        self.assertEqual(item['data']['orderNumber'], self.order.order_number)
        self.assertEqual(self.client.patch(f"{self.url}{item['id']}/read/?audience=customer").status_code, 200)
        self.assertTrue(self.client.get(inbox).json()['results'][2]['isRead'])
        self.assertEqual(self.client.get(inbox + '&page_size=1').json()['unreadCount'], 3)
        self.assertEqual(self.client.post(self.url + 'mark-all-read/?audience=customer').json()['markedCount'], 3)
        self.assertEqual(self.client.get(inbox + '&unread=true').json()['count'], 0)

    def test_private_even_from_staff_and_other_buyers(self):
        from apps.orders.models import DeliveryEvent

        DeliveryEvent.objects.create(order=self.order, action='arrived')
        notice = Notification.objects.get(target_role='customer')
        for role in ('admin', 'customer'):
            other = User.objects.create_user(username=role, email=f'{role}@example.com', role=role)
            self.client.force_authenticate(other)
            for query in ('', '?audience=customer'):
                self.assertEqual(self.client.get(self.url + query).json()['count'], 0)
                self.assertEqual(self.client.patch(f'{self.url}{notice.pk}/read/{query}').status_code, 404)
                self.client.post(self.url + 'mark-all-read/' + query)
        notice.refresh_from_db()
        self.assertFalse(notice.is_read)

    def test_guest_order_does_not_create_an_inbox_item(self):
        from apps.orders.models import OrderEvent

        self.order.customer = None
        self.order.save()
        OrderEvent.objects.create(order=self.order, status='pending')
        self.assertFalse(Notification.objects.filter(target_role='customer').exists())
