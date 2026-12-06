from django.test import TestCase

from retrospective.tests import make_member

from .models import ReportToken


class ReportLinkTokenTests(TestCase):
    """
    The emailed report link signs in a visitor who is signed out, and never
    switches a signed-in member to another account.
    """

    def setUp(self):
        self.member = make_member("11111111")
        self.attacker = make_member("22222222")

    def signed_in_user_id(self):
        return self.client.session.get("_auth_user_id")

    def test_link_signs_in_a_signed_out_visitor(self):
        token = ReportToken.objects.create(member=self.member)

        self.client.get("/report/symptoms", {"login_token": token.token})

        self.assertEqual(self.signed_in_user_id(), str(self.member.user.pk))

    def test_link_for_another_account_does_not_switch_accounts(self):
        self.client.force_login(self.member.user)
        token = ReportToken.objects.create(member=self.attacker)

        self.client.get("/report/symptoms", {"login_token": token.token})

        self.assertEqual(self.signed_in_user_id(), str(self.member.user.pk))

    def test_invalid_token_does_not_sign_out(self):
        self.client.force_login(self.member.user)

        self.client.get("/report/symptoms", {"login_token": "nonsense"})

        self.assertEqual(self.signed_in_user_id(), str(self.member.user.pk))
