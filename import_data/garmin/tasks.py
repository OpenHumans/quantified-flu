from datetime import datetime, timedelta
import secrets
import time

from import_data.models import GarminMember
from ohapi import api

from import_data.helpers import write_jsonfile_to_tmp_dir, download_to_json, unix_time_seconds
from retrospective.tasks import analyze_existing_events, analyze_existing_reports

from celery import shared_task
from collections import defaultdict
from requests_oauthlib import OAuth1Session
from django.conf import settings


MAX_FILE_BYTES = 256000000 # 256 MB
MIN_GARMIN_YEAR = 2015 # that's when the smart watches with tracking capabilities came out
DAYS_PER_BACKFILL = 10
SLEEP_BETWEEN_BACKFILL_CALLS_SECS = 10


@shared_task
def handle_backfill(garmin_user_id):
    garmin_member = GarminMember.objects.get(userid=garmin_user_id)
    oauth = OAuth1Session(
        client_key=settings.GARMIN_KEY,
        client_secret=settings.GARMIN_SECRET,
        resource_owner_key=garmin_member.access_token,
        resource_owner_secret=garmin_member.access_token_secret)

    end_date =  datetime.utcnow()
    start_date = end_date - timedelta(days=DAYS_PER_BACKFILL)

    while start_date.year >= MIN_GARMIN_YEAR:

        start_epoch = unix_time_seconds(start_date)
        end_epoch = unix_time_seconds(end_date)

        summary_url = "https://healthapi.garmin.com/wellness-api/rest/backfill/dailies?summaryStartTimeInSeconds={}&summaryEndTimeInSeconds={}".format(
            start_epoch, end_epoch)
        # this schedules a backfill


        res = oauth.get(url=summary_url)
        if res.status_code != 202:
            raise Exception("Invalid backlfill query response: {},{}".format(res.content, res.status_code))
        else:
            print("Called async backfill for {}-{}".format(start_date, end_date))
        time.sleep(SLEEP_BETWEEN_BACKFILL_CALLS_SECS)
        end_date = end_date - timedelta(days=DAYS_PER_BACKFILL)
        start_date = start_date - timedelta(days=DAYS_PER_BACKFILL)
    return res


def authenticated_dailies(data):
    """
    Keep only the summaries whose userAccessToken is the stored token of the
    Garmin user they name. The push endpoint is public, so a summary that
    does not carry its user's token did not come from Garmin.
    """
    summaries = data.get('dailies', [])
    user_ids = {summary.get('userId') for summary in summaries}
    tokens = dict(
        GarminMember.objects.filter(userid__in=user_ids).values_list('userid', 'access_token')
    )
    return {
        'dailies': [
            summary for summary in summaries
            if tokens.get(summary.get('userId'))
            and secrets.compare_digest(str(summary.get('userAccessToken') or ''),
                                       tokens[summary['userId']])
        ]
    }


@shared_task
def handle_dailies(json):
    user_maps = dailies_to_user_maps(authenticated_dailies(json))

    for user_id in user_maps:
        # get existing file and merge
        user_map = user_maps[user_id]
        existing_user_map, existing_file_id = get_existing_data(user_id)
        print('existing data')
        print(len(existing_user_map.get('dailies')))
        print('new data')
        print(len(user_map['dailies']))
        if existing_user_map:
            user_map = merge_user_maps(user_map, existing_user_map)
        print('target data')
        print(len(user_map['dailies']))
        upload_user_dailies(user_id, user_map, existing_file_id)

        django_user_id = get_django_user_id_from_garmin_id(user_id)

        analyze_existing_events(django_user_id)
        analyze_existing_reports(django_user_id)


def get_django_user_id_from_garmin_id(garmin_user_id):
    oh_user = get_oh_user_from_garmin_id(garmin_user_id)
    return oh_user.user.id


def get_existing_data(garmin_user_id):
    oh_user = get_oh_user_from_garmin_id(garmin_user_id)
    member = api.exchange_oauth2_member(oh_user.get_access_token())
    for dfile in member['data']:
        if 'Garmin' in dfile['metadata']['tags']:
            download_url = dfile['download_url']
            return download_to_json(download_url), dfile['id']
    return {'dailies':[]}, None


def create_metadata():
    return {
        'description':
            'Garmin dailies heart rate data.',
        'tags': ['Garmin', 'heart rate'],
        'updated_at': str(datetime.utcnow()),
    }


def upload_user_dailies(garmin_user_id, user_map, existing_file_id):

    min_date = earliest_date(user_map)
    fn = write_jsonfile_to_tmp_dir('garmin-dailies.json', user_map)
    oh_user = get_oh_user_from_garmin_id(garmin_user_id)
    api.upload_aws(fn, create_metadata(),
                                  oh_user.get_access_token(),
                                  project_member_id=oh_user.oh_id,
                                  max_bytes=MAX_FILE_BYTES)

    oh_user.garmin_member.last_updated = datetime.now()
    if not oh_user.garmin_member.earliest_available_data or \
            (oh_user.garmin_member.earliest_available_data and min_date < oh_user.garmin_member.earliest_available_data.replace(tzinfo=None)):
        oh_user.garmin_member.earliest_available_data = min_date
    oh_user.garmin_member.save()
    if existing_file_id:
        api.delete_file(oh_user.get_access_token(), file_id=existing_file_id)


def earliest_date(user_map):
    min_ts = None
    for summary in user_map['dailies']:
        start_ts = summary['startTimeInSeconds']
        if min_ts is None or start_ts < min_ts:
            min_ts = start_ts

    return datetime.utcfromtimestamp(min_ts)


def get_oh_user_from_garmin_id(garmin_user_id):
    garmin_member = GarminMember.objects.get(userid=garmin_user_id)
    return garmin_member.member


def dailies_to_user_maps(data):
    """

    :param data:
    :return: a dictionary of garmin user id to a dictionary {"dailies": lists of summaries for said user
    """
    res = defaultdict(lambda: {"dailies": []})

    keys_to_store = ['averageHeartRateInBeatsPerMinute',
                     'maxHeartRateInBeatsPerMinute',
                     'minHeartRateInBeatsPerMinute',
                     'timeOffsetHeartRateSamples',
                     'startTimeOffsetInSeconds',
                     'summaryId',
                     'startTimeInSeconds',
                     'calendarDate']

    for user_dailies in data['dailies']:
        userId = user_dailies['userId']
        data_to_store = {}
        for k in keys_to_store:
            data_to_store[k] = user_dailies.get(k, None)
        res[userId]['dailies'].append(data_to_store)

    return res


def merge_user_maps(um1, um2):

    new_map = {"dailies": []}
    seen_summary_ids = set()

    for summary in um1['dailies'] + um2['dailies']:
        if summary['summaryId'] in seen_summary_ids:
            print("already seen {}".format(summary['summaryId']))
            continue
        else:
            seen_summary_ids.add(summary['summaryId'])
            new_map['dailies'].append(summary)

    return new_map

