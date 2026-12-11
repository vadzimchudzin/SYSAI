import asyncio
import threading
import datetime as dt
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from telethon import errors, types
from telethon.tl.functions import stories as requests

from app import settings_store, siyai_stories as stories, userbot

NOW = dt.datetime(2026, 12, 11, 10, tzinfo=dt.timezone.utc)
ARTICLES = [stories.Story(f'news:{i}', f'Проверенная новость {i}', 'news', f'https://sysat.by/news/test-{i}/')
            for i in range(3)]


def _enable(**values):
    settings_store.set_many({stories.KEY: {**stories.DEFAULT, 'enabled': True, **values}})


def _feed(*items):
    return ('<rss><channel>' + ''.join(items) + '</channel></rss>').encode()


def _item(link, title='Новость с &amp; знаком', date='Thu, 10 Dec 2026 08:00:00 +0000', guid=''):
    return f'<item><title>{title}</title><link>{link}</link><pubDate>{date}</pubDate><guid>{guid}</guid></item>'


@pytest.fixture
def scheduler(monkeypatch):
    read_feed = Mock(return_value=ARTICLES)
    send = Mock(return_value=31)
    monkeypatch.setattr(stories, 'fetch_news', read_feed)
    monkeypatch.setattr(stories, '_image', lambda _: b'generated jpeg')
    monkeypatch.setattr(userbot, 'story_account_ready', lambda: None)
    monkeypatch.setattr(userbot, 'publish_story', send)
    return read_feed, send


def test_opt_in_and_strict_form_allowlist(scheduler):
    read_feed, send = scheduler
    assert stories.current()['enabled'] is False
    assert stories.tick(NOW)['status'] == 'disabled'
    read_feed.assert_not_called()
    send.assert_not_called()
    assert stories.clean({}) == {}
    base = {'present_siyai_stories': '1', 'siyai_stories_enabled': 'on', 'siyai_stories_memes': '1'}
    data = stories.clean(base)[stories.KEY]
    assert data['enabled'] and data['memes'] and data['source'] == stories.SOURCE
    for key, value in [('source', 'https://sysat.by.evil.test/feed/'), ('quiet_to', '24:00'), ('daily_cap', '0'),
                       ('cadence_minutes', '0'), ('cadence_minutes', '59.5')]:
        with pytest.raises(ValueError):
            stories.clean({**base, 'siyai_stories_' + key: value})


def test_rss_filters_citations_dates_and_canonical_dedup():
    items = stories.parse_feed(_feed(
        _item('https://sysat.by/news/valid/?utm_source=rss'),
        _item('https://www.sysat.by/news/valid', title='Другая версия'),
        _item('https://sysat.by.evil.test/news/invalid/'),
        _item('https://sysat.by@evil.test/news/invalid/'),
        _item('https://sysat.by:443/news/invalid/'),
        _item('https://sysat.by/news/%2fabc/'),
        _item('https://sysat.by/news/stale/', date='Tue, 10 Nov 2026 08:00:00 +0000'),
        _item('https://sysat.by/news/future/', date='Sat, 12 Dec 2026 08:00:00 +0000'),
    ), NOW)
    assert len(items) == 2
    assert items[0].key == items[1].key
    assert stories._caption(items[0]) == 'Новости SYSAT.BY\nНовость с & знаком\nИсточник: https://sysat.by/news/valid/'
    with pytest.raises(ValueError):
        stories.parse_feed(b'<!DOCTYPE rss [<!ENTITY title "spoof">]><rss/>', NOW)


def test_long_caption_short_source_must_redirect_to_exact_article(monkeypatch):
    url = 'https://sysat.by/news/' + 'article-' * 25 + '/'
    short = 'https://sysat.by/?p=123'
    story = stories.parse_feed(_feed(_item(url, title='🌟' * 400, guid=short)), NOW)[0]
    request = Mock(return_value=httpx.Response(301, headers={'location': url + '?p=123'}))
    monkeypatch.setattr(httpx, 'head', request)
    caption = stories._caption(story)
    request.assert_called_once_with(short, follow_redirects=False, trust_env=False, timeout=5)
    assert caption.endswith('…\nИсточник: ' + short)
    assert len(caption.encode('utf-16-le')) // 2 <= 200
    request.return_value = httpx.Response(302, headers={'location': 'https://other.test/a/'})
    with pytest.raises(ValueError):
        stories._caption(story)


def test_cadence_daily_limit_and_durable_dedup(scheduler):
    read_feed, send = scheduler
    _enable(cadence_minutes=60, daily_cap=2)
    assert stories.tick(NOW)['story_id'] == 31
    assert stories.current()['status'] == 'published'
    assert stories.tick(NOW + dt.timedelta(minutes=59))['status'] == 'cadence'
    assert stories.tick(NOW + dt.timedelta(hours=1))['story_id'] == 31
    assert stories.tick(NOW + dt.timedelta(hours=3))['status'] == 'daily_cap'
    assert read_feed.call_count == 2
    assert [call.args[1].splitlines()[1] for call in send.call_args_list] == ['Проверенная новость 0', 'Проверенная новость 1']
    assert stories.tick(NOW + dt.timedelta(days=1))['status'] == 'published'
    assert send.call_args.args[1].endswith('/test-2/')
    assert stories.tick(NOW + dt.timedelta(days=2))['status'] == 'no_news'
    assert send.call_count == 3


def test_lost_acknowledgement_never_retries_same_news(scheduler):
    _, send = scheduler
    _enable(cadence_minutes=30)
    send.side_effect = [TimeoutError(), None]
    assert stories.tick(NOW)['status'] == 'blocked'
    assert stories.current()['story_id'] is None
    assert stories.tick(NOW + dt.timedelta(hours=1))['status'] == 'blocked'
    assert send.call_count == 2
    assert send.call_args_list[0].kwargs['random_id'] != send.call_args_list[1].kwargs['random_id']
    assert stories.current()['story_id'] is None


def test_definite_rejection_can_retry_after_backoff(scheduler):
    _, send = scheduler
    _enable()
    send.side_effect = [userbot.StoryBlocked('Telegram blocked', 300), 22]
    assert stories.tick(NOW)['message'] == 'Telegram blocked'
    assert stories.tick(NOW + dt.timedelta(minutes=4))['status'] == 'blocked'
    assert stories.tick(NOW + dt.timedelta(minutes=5))['story_id'] == 22
    assert send.call_args_list[0] == send.call_args_list[1]


def test_quiet_hours_and_feed_outage_publish_nothing_even_with_memes(scheduler, monkeypatch):
    read_feed, send = scheduler
    monkeypatch.setattr(stories.config, 'TIMEZONE', 'Europe/Minsk')
    _enable(memes=True)
    assert stories.tick(NOW + dt.timedelta(hours=9))['status'] == 'quiet'
    read_feed.assert_not_called()
    read_feed.side_effect = httpx.ConnectError('offline')
    assert stories.tick(NOW)['status'] == 'blocked'
    send.assert_not_called()


def test_memes_only_after_news_and_once_per_iso_week(scheduler):
    read_feed, send = scheduler
    read_feed.return_value = ARTICLES[:1]
    _enable(memes=True, cadence_minutes=30, daily_cap=3)
    assert stories.tick(NOW)['status'] == 'published'
    assert stories.tick(NOW + dt.timedelta(hours=1))['status'] == 'published'
    assert send.call_args.args[1].startswith('Шутка от Сияй · не новость\n')
    assert stories.tick(NOW + dt.timedelta(hours=2))['status'] == 'no_news'
    assert send.call_count == 2


def test_state_insert_and_update_are_atomic_compare_and_swap():
    before, stale = stories._read_state()
    assert not before and stale is None
    assert stories._save_state({'a': 1}, stale)
    assert not stories._save_state({'a': 2}, stale)
    current, version = stories._read_state()
    assert current == {'a': 1}
    assert stories._save_state({'a': 3}, version)
    assert not stories._save_state({'a': 4}, version)
    assert stories._read_state()[0] == {'a': 3}


class FakeClient:
    def __init__(self, *, bot=False, slots=1, confirmation=42, capability_error=None):
        self.bot, self.slots = bot, slots
        self.confirmation, self.capability_error = confirmation, capability_error
        self.calls = []

    async def get_me(self):
        return SimpleNamespace(id=1, bot=self.bot)

    async def upload_file(self, data):
        assert data.name.endswith('.jpg')
        assert data.read() == b'jpeg'
        return types.InputFile(4, 1, data.name, 'md5')

    async def __call__(self, request, **kwargs):
        assert kwargs['flood_sleep_threshold'] == 0
        self.calls.append(request)
        if isinstance(request, requests.CanSendStoryRequest):
            if self.capability_error:
                raise self.capability_error
            return types.stories.CanSendStoryCount(self.slots)
        assert isinstance(request, requests.SendStoryRequest)
        return SimpleNamespace(updates=[types.UpdateStoryID(id=self.confirmation, random_id=request.random_id)]
                               if self.confirmation else [])


def _backend(client):
    backend = userbot.TelethonBackend()
    backend._client = client
    backend._run = lambda coroutine, timeout: asyncio.run(coroutine)
    return backend


def test_telethon_stories_uses_self_contacts_and_confirmed_id_only():
    client = FakeClient()
    backend = _backend(client)
    assert backend.publish_story(b'jpeg', 'caption', 819) == 42
    preflight, published = client.calls
    assert isinstance(preflight.peer, types.InputPeerSelf)
    assert isinstance(published.peer, types.InputPeerSelf)
    assert isinstance(published.privacy_rules[0], types.InputPrivacyValueAllowContacts)
    assert published.noforwards and published.period == 86400 and published.random_id == 819
    client.confirmation = None
    with pytest.raises(RuntimeError, match='matching story'):
        backend.publish_story(b'jpeg', 'caption', 820)


@pytest.mark.parametrize('client_args, expected', [
    ({'bot': True}, 'не из бота'),
    ({'slots': 0}, 'нет свободных мест'),
    ({'capability_error': errors.PremiumAccountRequiredError(None)}, 'Premium'),
    ({'capability_error': errors.BotMethodInvalidError(None)}, 'не может публиковать'),
])
def test_telethon_capability_failures_never_upload_or_send(client_args, expected):
    client = FakeClient(**client_args)
    with pytest.raises(userbot.StoryBlocked, match=expected):
        _backend(client).publish_story(b'jpeg', 'caption', 8)
    assert all(isinstance(req, requests.CanSendStoryRequest) for req in client.calls)


def test_feed_does_not_follow_redirect_or_accept_oversize(monkeypatch):
    client_type = httpx.Client
    calls = []
    response = httpx.Response(302, headers={'location': 'https://elsewhere.test/feed.xml'})

    def handler(request):
        calls.append(str(request.url))
        return response

    def client(**kwargs):
        assert kwargs['follow_redirects'] is False
        assert kwargs['trust_env'] is False
        return client_type(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, 'Client', client)
    with pytest.raises(httpx.HTTPStatusError):
        stories.fetch_news(NOW)
    assert calls == [stories.SOURCE]
    response = httpx.Response(200, stream=httpx.ByteStream(b'x' * (stories.MAX_FEED_BYTES + 1)))
    with pytest.raises(ValueError, match='лимит чтения'):
        stories.fetch_news(NOW)
    response = httpx.Response(200, stream=httpx.ByteStream(_feed(_item('https://sysat.by/news/a/'))))
    assert stories.fetch_news(NOW)[0].url == 'https://sysat.by/news/a/'


def test_local_no_account_and_disabled_mid_preparation_never_send(scheduler, monkeypatch):
    read, send = scheduler
    _enable()
    preflight = Mock(side_effect=userbot.StoryBlocked('Подключите личный аккаунт', 120))
    monkeypatch.setattr(userbot, 'story_account_ready', preflight)
    assert stories.tick(NOW)['message'] == 'Подключите личный аккаунт'
    read.assert_not_called()
    send.assert_not_called()
    preflight.side_effect = None

    def disable_while_preparing(_):
        _enable(enabled=False)
        return b'jpeg'

    monkeypatch.setattr(stories, '_image', disable_while_preparing)
    assert stories.tick(NOW + dt.timedelta(minutes=3))['status'] == 'settings_changed'
    assert stories.current()['enabled'] is False
    send.assert_not_called()


def test_expired_inflight_reservation_is_not_replayed(scheduler):
    _, send = scheduler
    _enable(cadence_minutes=30)
    timestamp = NOW.timestamp() - 700
    assert stories._save_state({'active_until': timestamp + 600, 'events': {ARTICLES[0].key: timestamp},
                                'last': stories._status('publishing', 'Ожидает подтверждения')}, None)
    assert stories.tick(NOW)['status'] == 'blocked'
    assert stories.current()['story_id'] is None
    send.assert_not_called()
    assert stories.tick(NOW + dt.timedelta(hours=1))['status'] == 'published'
    assert send.call_args.args[1].endswith('/test-1/')


def test_restart_during_dispatched_story_keeps_one_worker_and_one_post(monkeypatch, scheduler):
    read, send = scheduler
    _enable()
    read.return_value = ARTICLES[:1]
    dispatch = threading.Event()
    finish = threading.Event()
    restarted = threading.Event()
    results = []
    real_tick = stories.tick

    def publish(*args, **kwargs):
        dispatch.set()
        assert finish.wait(5)
        return 31

    def tick(*, _stop_event):
        outcome = real_tick(NOW, _stop_event=_stop_event)
        results.append((outcome['status'], threading.get_ident()))
        if len(results) == 2:
            restarted.set()

    send.side_effect = publish
    monkeypatch.setattr(stories, 'tick', tick)
    stories.start()
    worker = stories._thread
    try:
        assert dispatch.wait(3)
        stories.start()  # active start is idempotent
        stories.stop()
        stories.start()  # returns even though Telegram has not responded
        stories.start()
        assert stories._thread is worker and not restarted.is_set()
        finish.set()
        assert restarted.wait(3)
        assert results == [('published', worker.ident), ('cadence', worker.ident)]
        assert send.call_count == 1
    finally:
        finish.set()
        stories.stop()
        worker.join(3)
    assert not worker.is_alive() and stories._thread is None


@pytest.mark.parametrize('restart', [False, True])
def test_stop_cancels_pending_rss_and_optional_restart_starts_fresh(monkeypatch, scheduler, restart):
    read, send = scheduler
    _enable()
    fetching = threading.Event()
    finish = threading.Event()
    second = threading.Event()
    results = []
    real_tick = stories.tick

    def fetch(now):
        if read.call_count == 1:
            fetching.set()
            assert finish.wait(5)
        return ARTICLES[:1]

    def tick(*, _stop_event):
        outcome = real_tick(NOW, _stop_event=_stop_event)
        results.append(outcome['status'])
        if len(results) == 2:
            second.set()

    read.side_effect = fetch
    monkeypatch.setattr(stories, 'tick', tick)
    stories.start()
    worker = stories._thread
    try:
        assert fetching.wait(3)
        stories.stop()
        if restart:
            stories.start()
        else:
            # A second stop cancels a restart queued while the first generation is still in flight.
            stories.start()
            stories.stop()
        send.assert_not_called()
        finish.set()
        if restart:
            assert second.wait(3)
            assert results == ['stopped', 'published']
            assert read.call_count == 2 and send.call_count == 1
        else:
            worker.join(3)
            assert results == ['stopped']
            send.assert_not_called()
    finally:
        finish.set()
        stories.stop()
        worker.join(3)
    assert not worker.is_alive() and stories._thread is None


def test_cancel_after_durable_reservation_releases_unsent_item(monkeypatch, scheduler):
    _, send = scheduler
    _enable()
    stop_event = threading.Event()
    save = stories._save_state

    def save_then_cancel(state, version):
        result = save(state, version)
        if result and state['last']['status'] == 'publishing':
            stop_event.set()
        return result

    with monkeypatch.context() as isolated:
        isolated.setattr(stories, '_save_state', save_then_cancel)
        assert stories.tick(NOW, _stop_event=stop_event)['status'] == 'stopped'
    assert stories._read_state()[0]['events'] == {}
    send.assert_not_called()
    assert stories.tick(NOW)['status'] == 'published'
    send.assert_called_once()
