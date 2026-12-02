"""
Custom user model, created on day one.

Swapping the user model after the first migration is painful, so it exists now even
though it only adds a few fields. Login is by email; there is no username.
"""
from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower


class UserManager(BaseUserManager):
    use_in_migrations = True

    def normalize_email(self, email):
        return (email or "").strip().lower()

    def get_by_natural_key(self, email):
        # Login (API, admin, createsuperuser) ignores case: Bob@x.com == bob@x.com
        return self.get(email__iexact=email)

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("Email is required")
        user = self.model(email=self.normalize_email(email), **extra)
        user.set_password(password)   # stores a hash, never the raw password
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        extra.setdefault("role", User.Role.ADMIN)
        return self.create_user(email, password, **extra)


class User(AbstractUser):
    class Role(models.TextChoices):
        USER = "user"
        MODERATOR = "moderator"
        ADMIN = "admin"

    username = None                       # remove the username field
    email = models.EmailField(unique=True)
    display_name = models.CharField(max_length=50, blank=True)
    reputation = models.IntegerField(default=0)   # no lower limit: rejections can push it negative
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.USER)
    is_email_verified = models.BooleanField(default=False)
    # Admins can turn review access off for someone even when the metrics would allow it.
    # Regular users cannot change this (it is read-only in the API and only editable in admin).
    reviewer_disabled = models.BooleanField(default=False)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        constraints = [
            # Bob@x.com and bob@x.com count as the same email
            models.UniqueConstraint(Lower("email"), name="users_email_lower_uq"),
            models.CheckConstraint(condition=Q(role__in=["user", "moderator", "admin"]), name="users_role_valid"),
        ]

    def __str__(self):
        return self.email

    @property
    def approved_submission_count(self):
        return self.submissions.filter(status="approved").count()

    @property
    def can_moderate(self):
        """Decides who sees the Review tab (UF10).

        Promoted roles always qualify. Everyone else must meet BOTH the reputation
        threshold and the accepted-submission count. An admin can disable a reviewer
        manually, which overrides the metrics (superusers keep access so the site
        cannot be locked out by accident).
        """
        if not self.is_active:
            return False
        if self.is_superuser:
            return True
        if self.reviewer_disabled:
            return False
        if self.role in (self.Role.MODERATOR, self.Role.ADMIN):
            return True

        rules = settings.BLOOM
        reputation_required = rules["MODERATOR_REPUTATION"]
        if reputation_required <= 0 or self.reputation < reputation_required:
            return False
        submissions_required = rules["REVIEWER_MIN_APPROVED_SUBMISSIONS"]
        return submissions_required <= 0 or self.approved_submission_count >= submissions_required

    @property
    def reviewer_eligibility(self):
        """Machine-readable version of can_moderate, with the metrics behind the answer."""
        rules = settings.BLOOM
        reputation_required = rules["MODERATOR_REPUTATION"]
        submissions_required = rules["REVIEWER_MIN_APPROVED_SUBMISSIONS"]
        approved_submissions = self.approved_submission_count

        if not self.is_active:
            reason = "inactive"
        elif self.is_superuser:
            reason = "superuser"
        elif self.reviewer_disabled:
            reason = "disabled"
        elif self.role in (self.Role.MODERATOR, self.Role.ADMIN):
            reason = "role"
        elif reputation_required <= 0:
            reason = "reputation_gate_disabled"
        elif self.reputation < reputation_required:
            reason = "reputation_too_low"
        elif approved_submissions < submissions_required:
            reason = "not_enough_approved_submissions"
        else:
            reason = "eligible"

        return {
            "eligible": reason in {"superuser", "role", "eligible"},
            "reason": reason,
            "disabled": self.reviewer_disabled,
            "reputation": self.reputation,
            "reputation_required": reputation_required,
            "approved_submissions": approved_submissions,
            "approved_submissions_required": submissions_required,
        }

    @property
    def public_name(self):
        return self.display_name or "Anonymous"
