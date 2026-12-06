from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.test import TestCase

from openhumans.models import OpenHumansMember

from .celery_googlefit import fetch_googlefit_data


class FetchGoogleFitDataTests(TestCase):
    def test_failed_fetch_is_not_queued_again(self):
        with mock.patch.object(fetch_googlefit_data, "apply_async") as apply_async:
            with self.assertRaises(OpenHumansMember.DoesNotExist):
                fetch_googlefit_data("00000000")

        apply_async.assert_not_called()


class OuraOAuthStateTests(TestCase):
    """
    The Oura OAuth state is a random value tied to the session, never a
    server secret.
    """

    def test_state_is_not_the_secret_key(self):
        response = self.client.get("/import_data/authorize-oura/")

        state = parse_qs(urlparse(response["Location"]).query)["state"][0]
        self.assertNotEqual(state, settings.SECRET_KEY)
        self.assertEqual(state, self.client.session["oura_oauth2_state"])

    def test_callback_rejects_a_state_this_session_did_not_start(self):
        self.client.get("/import_data/authorize-oura/")

        with mock.patch("import_data.views.requests.post") as post:
            response = self.client.get(
                "/import_data/complete-oura/",
                {"state": settings.SECRET_KEY, "code": "x"},
            )

        self.assertEqual(response.status_code, 302)
        post.assert_not_called()
