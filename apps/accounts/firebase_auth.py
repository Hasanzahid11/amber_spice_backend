import logging
import os
import threading
from pathlib import Path

import firebase_admin
from firebase_admin import auth as firebase_auth, credentials
from google.auth.credentials import AnonymousCredentials
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from django.conf import settings
from django.db import IntegrityError, transaction
from rest_framework import status, authentication, exceptions

logger = logging.getLogger(__name__)
_credential_status_logged = False
_firebase_app_lock = threading.Lock()


class FirebaseAdminUnavailable(exceptions.APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = (
        'Firebase Admin credentials are unavailable. Configure '
        'FIREBASE_SERVICE_ACCOUNT_PATH or Google Application Default Credentials.'
    )
    default_code = 'firebase_admin_unavailable'


def _log_credential_status():
    global _credential_status_logged
    if _credential_status_logged:
        return
    _credential_status_logged = True
    path = _credential_path()
    if not path:
        local_key = Path(settings.BASE_DIR) / 'firebase-service-account.json'
        logger.warning(
            "Firebase service-account credentials are not configured. "
            "Token verification will FAIL. Drop the private key at %s "
            "(Firebase console -> Project settings -> Service accounts -> "
            "Generate new private key), or set FIREBASE_SERVICE_ACCOUNT_PATH / "
            "GOOGLE_APPLICATION_CREDENTIALS, then restart the backend.",
            local_key,
        )
    else:
        logger.info("Using Firebase service-account credentials at %s", path)


def _credential_path():
    credential_path = (
        os.getenv('FIREBASE_SERVICE_ACCOUNT_PATH')
        or os.getenv('GOOGLE_APPLICATION_CREDENTIALS')
    )
    if not credential_path:
        local_credential = Path(settings.BASE_DIR) / 'firebase-service-account.json'
        if local_credential.is_file():
            credential_path = str(local_credential)
    return credential_path


def get_firebase_app():
    _log_credential_status()
    try:
        return firebase_admin.get_app()
    except ValueError:
        # Multiple requests can arrive while the ASGI worker is starting. The
        # lock makes initialization idempotent instead of allowing two callers
        # to race into firebase_admin.initialize_app().
        with _firebase_app_lock:
            try:
                return firebase_admin.get_app()
            except ValueError:
                credential_path = _credential_path()
                if credential_path:
                    credential = credentials.Certificate(credential_path)
                    return firebase_admin.initialize_app(credential)
                return firebase_admin.initialize_app(
                    AnonymousCredentials(),
                    {'projectId': settings.FIREBASE_PROJECT_ID},
                )


def get_firebase_admin_app():
    try:
        app = firebase_admin.get_app('firebase-admin')
    except ValueError:
        try:
            credential_path = _credential_path()
            credential = credentials.Certificate(credential_path) if credential_path else None
            app = firebase_admin.initialize_app(
                credential,
                {'projectId': settings.FIREBASE_PROJECT_ID},
                name='firebase-admin',
            )
        except Exception as exc:
            raise FirebaseAdminUnavailable() from exc

    try:
        app.credential.get_credential()
    except Exception as exc:
        raise FirebaseAdminUnavailable() from exc
    return app


class FirebaseAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = 'apps.accounts.firebase_auth.FirebaseAuthentication'
    name = 'FirebaseBearer'

    def get_security_definition(self, auto_schema):
        return {
            'type': 'http',
            'scheme': 'bearer',
            'bearerFormat': 'Firebase ID Token',
        }


class FirebaseAuthentication(authentication.BaseAuthentication):
    keyword = 'Bearer'

    def authenticate_header(self, request):
        return self.keyword

    def authenticate(self, request):
        auth_header = authentication.get_authorization_header(request).split()
        if not auth_header or auth_header[0].lower() != self.keyword.lower().encode():
            return None
        if len(auth_header) != 2:
            raise exceptions.AuthenticationFailed('Invalid authorization header.')

        token = auth_header[1].decode("utf-8")
        try:
            firebase_app = get_firebase_app()
        except Exception as exc:
            logger.exception('Firebase verification is unavailable because the SDK could not initialize')
            raise FirebaseAdminUnavailable() from exc
        try:
            decoded = firebase_auth.verify_id_token(token, app=firebase_app)
        except Exception as exc:
            raise exceptions.AuthenticationFailed('Invalid or expired Firebase ID token.') from exc

        uid = decoded.get("uid")
        if not uid:
            raise exceptions.AuthenticationFailed('Firebase token is missing its user ID.')

        from django.contrib.auth import get_user_model

        User = get_user_model()
        user = User.objects.filter(firebase_uid=uid).first()
        if not user:
            email = decoded.get("email")
            if not email:
                raise exceptions.AuthenticationFailed('Firebase account has no email address.')
            email_user = User.objects.filter(email__iexact=email).first()
            if email_user and email_user.role != User.Role.CUSTOMER:
                raise exceptions.AuthenticationFailed(
                    'This email belongs to a restaurant staff account. Use the staff sign-in instead.'
                )
            user = email_user
            if user:
                if user.firebase_uid:
                    raise exceptions.AuthenticationFailed(
                        'This account is already linked to another Firebase user.'
                    )
                user.firebase_uid = uid
                user.save(update_fields=["firebase_uid"])

        if not user:
            email = decoded.get('email')
            if not email:
                raise exceptions.AuthenticationFailed('Firebase account has no email address.')
            name = decoded.get("name") or email.split("@")[0]
            name_parts = str(name).strip().split(maxsplit=1)
            username_base = email.split('@')[0].replace('.', '_').replace('+', '_')
            username = username_base
            counter = 1
            while User.objects.filter(username=username).exists():
                username = f'{username_base}{counter}'
                counter += 1
            user = User.objects.create(
                firebase_uid=uid,
                email=email,
                username=username,
                first_name=name_parts[0] if name_parts else '',
                last_name=name_parts[1] if len(name_parts) > 1 else '',
                role=User.Role.CUSTOMER,
                is_staff=False,
            )
            user.set_unusable_password()
            user.save(update_fields=['password'])
        if not user.is_active:
            raise exceptions.AuthenticationFailed('This account has been deactivated.')

        email = (decoded.get("email") or "").strip()
        if email and email.casefold() != user.email.casefold():
            self._sync_email(user, email, firebase_app)

        return (user, decoded)

    @staticmethod
    def _sync_email(user, email, firebase_app):
        # A previously issued token can still contain the old email.
        try:
            record = firebase_auth.get_user(user.firebase_uid, app=firebase_app)
        except firebase_auth.UserNotFoundError as exc:
            raise exceptions.AuthenticationFailed('Firebase account no longer exists.') from exc
        except Exception as exc:
            raise FirebaseAdminUnavailable() from exc

        if (record.disabled or not record.email_verified
                or (record.email or '').casefold() != email.casefold()):
            raise exceptions.AuthenticationFailed('Verify your new email and sign in again.')

        User = type(user)
        conflict = 'This email is linked to another account. Contact support.'
        try:
            with transaction.atomic():
                if User.objects.exclude(pk=user.pk).filter(email__iexact=email).exists():
                    raise exceptions.AuthenticationFailed(conflict)
                user.email = record.email
                user.save(update_fields=['email'])
        except IntegrityError as exc:
            raise exceptions.AuthenticationFailed(conflict) from exc
