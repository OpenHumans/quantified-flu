from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.test import TestCase


class OpenHumansLoginStateTests(TestCase):
    """
    An Open Humans login finishes only in the browser that started it.
    """

    def test_login_sends_a_session_state(self):
        response = self.client.get("/openhumans/login/")

        state = parse_qs(urlparse(response["Location"]).query)["state"][0]
        self.assertEqual(state, self.client.session["openhumans_oauth2_state"])

    def test_callback_without_this_sessions_state_does_not_log_in(self):
        with mock.patch(
            "openhumans.models.OpenHumansMember.oh_code_to_member"
        ) as code_to_member:
            for path in ["/openhumans/complete/", "/openhumans/complete"]:
                self.client.get(path, {"code": "attacker-code"})

        code_to_member.assert_not_called()

    def test_callback_with_this_sessions_state_exchanges_the_code(self):
        self.client.get("/openhumans/login/")
        state = self.client.session["openhumans_oauth2_state"]

        with mock.patch(
            "openhumans.models.OpenHumansMember.oh_code_to_member", return_value=None
        ) as code_to_member:
            self.client.get("/openhumans/complete/", {"code": "c", "state": state})

        code_to_member.assert_called_once_with(code="c")
