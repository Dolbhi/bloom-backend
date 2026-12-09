from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from core.permissions import IsModerator, IsVerified, is_moderator


def stub_user(**overrides):
    values = {
        "is_authenticated": True,
        "is_email_verified": True,
        "can_moderate": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class PermissionClassTests(SimpleTestCase):
    factory = APIRequestFactory()

    def request_for(self, user):
        request = self.factory.get("/")
        request.user = user
        return request

    def test_anonymous_user_is_rejected_by_both_permissions(self):
        request = self.request_for(AnonymousUser())
        self.assertFalse(IsModerator().has_permission(request, None))
        self.assertFalse(IsVerified().has_permission(request, None))
        self.assertFalse(is_moderator(AnonymousUser()))

    def test_verified_non_moderator_can_write_but_not_moderate(self):
        request = self.request_for(stub_user(can_moderate=False))
        self.assertTrue(IsVerified().has_permission(request, None))
        self.assertFalse(IsModerator().has_permission(request, None))
        self.assertFalse(is_moderator(request.user))

    def test_unverified_moderator_can_moderate_but_not_write(self):
        request = self.request_for(stub_user(is_email_verified=False, can_moderate=True))
        self.assertFalse(IsVerified().has_permission(request, None))
        self.assertTrue(IsModerator().has_permission(request, None))
        self.assertTrue(is_moderator(request.user))

    def test_verified_moderator_passes_both_permissions(self):
        request = self.request_for(stub_user(can_moderate=True))
        self.assertTrue(IsVerified().has_permission(request, None))
        self.assertTrue(IsModerator().has_permission(request, None))

    def test_missing_user_is_rejected(self):
        request = self.request_for(None)
        self.assertFalse(IsModerator().has_permission(request, None))
        self.assertFalse(IsVerified().has_permission(request, None))
        self.assertFalse(is_moderator(None))

    def test_denied_permissions_explain_why(self):
        self.assertIn("verified", IsVerified.message.lower())
        self.assertIn("moderator", IsModerator.message.lower())
