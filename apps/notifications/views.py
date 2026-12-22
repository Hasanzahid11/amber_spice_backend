from rest_framework import permissions, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view, inline_serializer

from .models import Notification
from .serializers import NotificationSerializer


class NotificationPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 100

    def paginate_queryset(self, queryset, request, view=None):
        self.unread_count = queryset.filter(is_read=False).count()
        return super().paginate_queryset(queryset, request, view)

    def get_paginated_response(self, data):
        response = super().get_paginated_response(data)
        response.data['unreadCount'] = self.unread_count
        return response

    def get_paginated_response_schema(self, schema):
        result = super().get_paginated_response_schema(schema)
        result['properties']['unreadCount'] = {'type': 'integer', 'minimum': 0}
        return result


@extend_schema(parameters=[OpenApiParameter(
    'audience', str, enum=['customer'],
    description='Use customer to restrict operations to your own order inbox, including on staff accounts.',
)])
@extend_schema_view(
    list=extend_schema(
        description='List notifications visible to the authenticated account.',
        parameters=[OpenApiParameter('unread', bool, description='Only return unread items.')],
    ),
)
class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = NotificationPagination

    def get_queryset(self):
        user = self.request.user
        if getattr(self, 'swagger_fake_view', False) or not getattr(user, 'is_authenticated', False):
            return Notification.objects.none()
        queryset = Notification.objects.all()

        # Role-based visibility
        if self.request.query_params.get('audience') == 'customer':
            queryset = queryset.filter(user=user, target_role='customer')
        elif user.is_superuser or user.role in ['admin', 'super_admin', 'manager']:
            queryset = queryset.exclude(target_role='customer')
        else:
            if user.role in ['kitchen_staff', 'chef']:
                queryset = queryset.filter(target_role__in=['kitchen', 'all'])
            elif user.role == 'delivery_staff':
                queryset = queryset.filter(target_role__in=['delivery', 'all'])
            else:
                queryset = queryset.filter(user=user)

        # Unread filter
        unread_only = self.request.query_params.get('unread')
        if unread_only and unread_only.lower() in ['true', '1']:
            queryset = queryset.filter(is_read=False)

        return queryset.order_by('-created_at', '-pk')

    @extend_schema(request=None, responses=inline_serializer(
        name='MarkNotificationsReadResult',
        fields={'message': serializers.CharField(), 'markedCount': serializers.IntegerField()},
    ))
    @action(detail=False, methods=['post'], url_path='mark-all-read')
    def mark_all_read(self, request):
        queryset = self.get_queryset().filter(is_read=False)
        count = queryset.update(is_read=True)
        return Response({'message': f'Marked {count} notifications as read.', 'markedCount': count})

    @extend_schema(request=None, responses=NotificationSerializer)
    @action(detail=True, methods=['patch', 'post'], url_path='read')
    def read(self, request, pk=None):
        notification = self.get_object()
        notification.is_read = True
        notification.save(update_fields=['is_read'])
        return Response(NotificationSerializer(notification).data)
