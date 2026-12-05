from unittest import mock

from django.test import TestCase

from openhumans.models import OpenHumansMember

from .celery_googlefit import fetch_googlefit_data


class FetchGoogleFitDataTests(TestCase):
    def test_failed_fetch_is_not_queued_again(self):
        with mock.patch.object(fetch_googlefit_data, "apply_async") as apply_async:
            with self.assertRaises(OpenHumansMember.DoesNotExist):
                fetch_googlefit_data("00000000")

        apply_async.assert_not_called()
