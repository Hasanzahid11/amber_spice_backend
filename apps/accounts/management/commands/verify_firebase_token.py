from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from apps.accounts.firebase_auth import _credential_path, get_firebase_app
from firebase_admin import auth as firebase_auth


class Command(BaseCommand):
    help = (
        "Verify a Firebase ID token with the backend's service-account credentials and "
        "show which Django account it maps to. Copy a real ID token from the browser "
        "(devtools console on the web app after sign-in) and pass it here."
    )

    def add_arguments(self, parser):
        parser.add_argument("token", type=str, help="Firebase ID token (JWT)")

    def handle(self, *args, **options):
        token = options["token"].strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()

        credential_path = _credential_path()
        if not credential_path:
            self.stderr.write(
                self.style.ERROR(
                    "Verification not possible: no Firebase service-account credentials found.\n"
                    "Place the private key at resturent_backend/firebase-service-account.json "
                    "(Firebase console -> Project settings -> Service accounts -> Generate new "
                    "private key) or set FIREBASE_SERVICE_ACCOUNT_PATH / "
                    "GOOGLE_APPLICATION_CREDENTIALS, then re-run."
                )
            )
            raise SystemExit(1)

        self.stdout.write(f"Using credentials: {credential_path}")
        try:
            decoded = firebase_auth.verify_id_token(token, app=get_firebase_app())
        except Exception as exc:
            self.stderr.write(self.style.ERROR(f"FAILED to verify token: {exc}"))
            raise SystemExit(1)

        self.stdout.write(self.style.SUCCESS("TOKEN VERIFIED OK"))
        for key in ("uid", "email", "email_verified", "name"):
            self.stdout.write(f"  {key} = {decoded.get(key)!r}")

        User = get_user_model()
        user = User.objects.filter(firebase_uid=decoded.get("uid")).first()
        if user is None and decoded.get("email"):
            user = User.objects.filter(email__iexact=decoded["email"]).first()
        if user:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Maps to Django account: {user.username} ({user.email}) "
                    f"role={user.role} firebase_uid={user.firebase_uid or 'not linked yet'}"
                )
            )
        else:
            self.stdout.write(self.style.WARNING("No matching Django account yet."))
