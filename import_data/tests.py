import json
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.test import Client, TestCase

from openhumans.models import OpenHumansMember
from retrospective.tests import make_member

from .celery_fitbit import fetch_fitbit_data
from .celery_googlefit import fetch_googlefit_data
from .garmin.tasks import authenticated_dailies
from .models import FitbitMember, GarminMember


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


class FitbitOAuthStateTests(TestCase):
    def setUp(self):
        self.member = make_member("11111111")
        self.client.force_login(self.member.user)

    def test_authorize_sends_a_session_state(self):
        response = self.client.get("/import_data/authorize-fitbit/")

        state = parse_qs(urlparse(response["Location"]).query)["state"][0]
        self.assertEqual(state, self.client.session["fitbit_oauth2_state"])

    def test_callback_rejects_a_state_this_session_did_not_start(self):
        self.client.get("/import_data/authorize-fitbit/")

        with mock.patch("import_data.views.requests.post") as post:
            response = self.client.get(
                "/import_data/complete-fitbit/", {"state": "attacker", "code": "x"}
            )

        self.assertEqual(response.status_code, 302)
        post.assert_not_called()

    def test_callback_without_state_is_rejected(self):
        with mock.patch("import_data.views.requests.post") as post:
            self.client.get("/import_data/complete-fitbit/", {"code": "x"})

        post.assert_not_called()


class GarminOAuthTests(TestCase):
    def setUp(self):
        self.member = make_member("11111111")
        self.client.force_login(self.member.user)

    def test_callback_from_a_flow_this_session_did_not_start_is_rejected(self):
        with mock.patch("import_data.views.garmin_oauth.GarminHealth") as garmin:
            response = self.client.get(
                "/import_data/complete-garmin/",
                {"oauth_token": "attacker-token", "oauth_verifier": "v"},
            )

        self.assertEqual(response.status_code, 302)
        garmin.assert_not_called()
        self.assertFalse(GarminMember.objects.exists())


class RemoveGarminTests(TestCase):
    def setUp(self):
        self.member = make_member("11111111")
        GarminMember.objects.create(
            member=self.member, userid="g1", access_token="t", access_token_secret="s"
        )

    def test_get_does_not_remove(self):
        self.client.force_login(self.member.user)

        with mock.patch("import_data.views.OAuth1Session") as session:
            self.client.get("/import_data/remove-garmin/")

        session.assert_not_called()
        self.assertTrue(GarminMember.objects.filter(member=self.member).exists())

    def test_post_without_csrf_token_does_not_remove(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.member.user)

        with mock.patch("import_data.views.OAuth1Session") as session:
            response = client.post("/import_data/remove-garmin/")

        self.assertEqual(response.status_code, 403)
        session.assert_not_called()
        self.assertTrue(GarminMember.objects.filter(member=self.member).exists())

    def test_member_post_removes(self):
        self.client.force_login(self.member.user)

        with mock.patch("import_data.views.OAuth1Session"):
            self.client.post("/import_data/remove-garmin/")

        self.assertFalse(GarminMember.objects.filter(member=self.member).exists())

    def test_garmin_notice_without_session_is_accepted(self):
        response = self.client.post(
            "/import_data/remove-garmin/",
            data=json.dumps({"deregistrations": [{"userId": "g1"}]}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)


class GarminDailiesTests(TestCase):
    def setUp(self):
        member = make_member("11111111")
        GarminMember.objects.create(member=member, userid="g1", access_token="right")

    def test_summaries_without_their_users_token_are_dropped(self):
        data = {
            "dailies": [
                {"userId": "g1", "userAccessToken": "right", "summaryId": "a"},
                {"userId": "g1", "userAccessToken": "forged", "summaryId": "b"},
                {"userId": "g1", "summaryId": "c"},
                {"userId": "unknown", "userAccessToken": "right", "summaryId": "d"},
            ]
        }

        kept = authenticated_dailies(data)["dailies"]

        self.assertEqual([summary["summaryId"] for summary in kept], ["a"])

    def test_oversized_push_is_refused_before_reading(self):
        with mock.patch("import_data.views.GARMIN_PUSH_MAX_BYTES", 10), mock.patch(
            "import_data.views.handle_dailies"
        ) as handle:
            response = self.client.post(
                "/import_data/garmin/dailies/",
                data=json.dumps({"dailies": [{"userId": "g1"}]}),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 413)
        handle.delay.assert_not_called()

    def test_push_is_queued(self):
        with mock.patch("import_data.views.handle_dailies") as handle:
            response = self.client.post(
                "/import_data/garmin/dailies/",
                data=json.dumps({"dailies": []}),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200)
        handle.delay.assert_called_once_with({"dailies": []})


class FetchFitbitDataTests(TestCase):
    """
    A Fitbit fetch requeues itself only when Fitbit says it is rate limited.
    """

    def setUp(self):
        member = make_member("11111111")
        self.fitbit_member = FitbitMember.objects.create(
            member=member, userid="f1", access_token="a", refresh_token="r"
        )

    def fetch(self, api_response):
        profile = mock.Mock(status_code=200)
        profile.json.return_value = {
            "user": {
                "encodedId": "f1",
                "memberSince": "2026-11-01",
                "averageDailySteps": 0,
                "height": 0,
                "strideLengthRunning": 0,
                "strideLengthWalking": 0,
                "weight": 0,
            }
        }
        with mock.patch.object(FitbitMember, "get_access_token", return_value="a"), \
                mock.patch("import_data.celery_fitbit.get_existing_fitbit",
                           side_effect=lambda member, urls: ({u["name"]: {} for u in urls}, None)), \
                mock.patch("import_data.celery_fitbit.replace_fitbit"), \
                mock.patch("import_data.celery_fitbit.time.sleep"), \
                mock.patch("import_data.celery_fitbit.requests.get",
                           side_effect=[profile] + [api_response] * 100):
            return fetch_fitbit_data(self.fitbit_member)

    def test_rate_limit_requeues(self):
        self.assertTrue(self.fetch(mock.Mock(status_code=429)))

    def test_other_failure_does_not_requeue(self):
        broken = mock.Mock(status_code=500)
        broken.json.side_effect = ValueError("not json")

        self.assertFalse(self.fetch(broken))
