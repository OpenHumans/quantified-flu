from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from openhumans.models import OpenHumansMember

from .models import RetrospectiveEvent, RetrospectiveEventAnalysis

User = get_user_model()


def make_member(oh_id):
    user = User.objects.create_user(username=oh_id)
    return OpenHumansMember.objects.create(
        oh_id=oh_id,
        user=user,
        access_token="a",
        refresh_token="r",
        token_expires=timezone.now() + timedelta(days=1),
    )


class AnalysisAccessTests(TestCase):
    """
    An event's wearable analysis is visible to its owner, and to everyone
    once the owner publishes the event.
    """

    def setUp(self):
        self.owner = make_member("11111111")
        self.event = RetrospectiveEvent.objects.create(
            member=self.owner, date=date(2026, 1, 1), certainty=5
        )
        self.analysis = RetrospectiveEventAnalysis.objects.create(
            event=self.event, graph_data='{"heart_rate": []}', graph_type="fitbit"
        )

    def urls(self):
        return [
            "/retrospective/graph_json/{}/".format(self.analysis.id),
            "/retrospective/view-graph/{}/".format(self.analysis.id),
        ]

    def test_anonymous_visitor_cannot_read_unpublished_analysis(self):
        for url in self.urls():
            self.assertEqual(self.client.get(url).status_code, 403, msg=url)

    def test_other_member_cannot_read_unpublished_analysis(self):
        self.client.force_login(make_member("22222222").user)

        for url in self.urls():
            self.assertEqual(self.client.get(url).status_code, 403, msg=url)

    def test_owner_can_read_unpublished_analysis(self):
        self.client.force_login(self.owner.user)

        response = self.client.get(self.urls()[0])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'{"heart_rate": []}')

    def test_anyone_can_read_published_analysis(self):
        self.event.published = True
        self.event.save()

        response = self.client.get(self.urls()[0])

        self.assertEqual(response.status_code, 200)
