"""Create private inbox items from the same events that drive order tracking."""
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.orders.models import DeliveryEvent, DeliveryMessage, OrderEvent

from .models import Notification


def notify_customer(order, event, title, message):
    if order.customer_id:
        Notification.objects.create(
            user_id=order.customer_id,
            target_role='customer',
            order=order,
            type='order_created' if event == 'pending' else 'order_status',
            title=title,
            message=message,
            data={'orderNumber': order.order_number, 'event': event},
        )


@receiver(post_save, sender=OrderEvent)
def order_update(sender, instance, created, raw, **kwargs):
    if raw or not created:
        return
    order = instance.order
    updates = {
        'pending': ('Order received', 'We’ve received your order.'),
        'preparing': ('In the kitchen', 'The kitchen is preparing your food.'),
        'ready': ('Your order is ready', 'Ready for collection.' if order.dining_type == 'takeaway' else 'The kitchen has finished preparing your order.'),
        'out_for_delivery': ('On the way', 'Your rider has picked up your order.'),
        'delivered': ('Order complete', 'Your order has been marked as complete.'),
        'cancelled': ('Order cancelled', 'Your order has been cancelled.'),
    }
    if instance.status in updates:
        notify_customer(order, instance.status, *updates[instance.status])


@receiver(post_save, sender=DeliveryEvent)
def delivery_update(sender, instance, created, raw, **kwargs):
    if raw or not created:
        return
    updates = {
        'arrived': ('Your rider has arrived', 'Open tracking to acknowledge their arrival.'),
        'cash_collected': ('Payment received', 'Your rider confirmed your payment.'),
        'returned': ('Order returned', 'Your order was returned to the restaurant.'),
    }
    if instance.action in updates:
        notify_customer(instance.order, instance.action, *updates[instance.action])


@receiver(post_save, sender=DeliveryMessage)
def rider_message(sender, instance, created, raw, **kwargs):
    if created and not raw and instance.sender_role == 'rider':
        notify_customer(instance.order, 'message', 'Message from your rider', 'Open tracking to read the message.')
