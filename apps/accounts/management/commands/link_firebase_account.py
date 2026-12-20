from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Link a Firebase account (its uid) to an existing Django staff account so the "
        "staff sign-in portal accepts it. Find the uid in the Firebase console "
        "(Authentication -> Users) or via verify_firebase_token."
    )

    def add_arguments(self, parser):
        parser.add_argument("firebase_uid", type=str, help="Firebase user ID (uid)")
        parser.add_argument(
            "username",
            type=str,
            help="Django username or email of the staff account to link",
        )

    def handle(self, *args, **options):
        User = get_user_model()
        firebase_uid = options["firebase_uid"].strip()
        identifier = options["username"].strip()

        user = User.objects.filter(username=identifier).first()
        if user is None:
            user = User.objects.filter(email__iexact=identifier).first()
        if user is None:
            self.stderr.write(self.style.ERROR(f"No user found for '{identifier}'."))
            raise SystemExit(1)

        if not user.is_staff and user.role == User.Role.CUSTOMER:
            self.stderr.write(
                self.style.WARNING(
                    f"'{user.username}' is a customer account. Linking it to a Firebase "
                    "uid is allowed, but the admin portal will still reject it: use a "
                    "staff/super_admin account for admin sign-in."
                )
            )

        occupant = User.objects.filter(firebase_uid=firebase_uid).first()
        if occupant and occupant.pk != user.pk:
            self.stderr.write(
                self.style.ERROR(
                    f"firebase_uid {firebase_uid!r} is already linked to "
                    f"'{occupant.username}'. Unlink it first (set firebase_uid=NULL on that row)."
                )
            )
            raise SystemExit(1)

        user.firebase_uid = firebase_uid
        user.save(update_fields=["firebase_uid"])
        self.stdout.write(
            self.style.SUCCESS(
                f"Linked firebase_uid {firebase_uid!r} -> {user.username} "
                f"({user.email}, role={user.role})."
            )
        )
        self.stdout.write(
            "Sign in through Firebase with that account's email and the admin portal "
            "will now authenticate as this Django user."
        )
