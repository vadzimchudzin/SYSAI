"""Opt-in, cited SYSAT.BY news in the AI employee's own Telegram Stories."""
import datetime as dt
import hashlib
import json
import logging
import re
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from . import config, settings_store, userbot
from .db import SessionLocal, Setting

SOURCE = 'https://sysat.by/feed/'
KEY = 'siyai_stories'
STATE = 'siyai_stories_state'
DEFAULT = dict(enabled=False, source=SOURCE, cadence_minutes=360, quiet_from='21:00',
               quiet_to='09:00', daily_cap=2, memes=False)
settings_store.DEFAULTS.setdefault(KEY, DEFAULT.copy())
MAX_FEED_BYTES = 1024 * 1024
UTC = dt.timezone.utc
log = logging.getLogger(__name__)
_tick_lock = threading.Lock()
_thread_lock = threading.Lock()
_requested_stop = None  # Per-generation event, or None when no worker is requested.
_thread = None


def _hour(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value, re.ASCII):
        raise ValueError('Тихие часы историй: укажите время в формате ЧЧ:ММ')
    return dt.time.fromisoformat(value)


def _number(value, low, high, name):
    if not re.fullmatch(r'[0-9]{1,5}', str(value)) or not low <= int(value) <= high:
        raise ValueError(f'{name}: необходимо целое число от {low} до {high}')
    return int(value)


def _validated(values):
    values = {**DEFAULT, **values}
    if values['source'] != SOURCE:
        raise ValueError('Разрешена только официальная RSS-лента https://sysat.by/feed/')
    for key in ('quiet_from', 'quiet_to'):
        _hour(values[key])
    values['cadence_minutes'] = _number(values['cadence_minutes'], 30, 10080, 'Интервал между историями, мин')
    values['daily_cap'] = _number(values['daily_cap'], 1, 10, 'Суточный лимит историй')
    for key in ('enabled', 'memes'):
        if type(values[key]) is not bool:
            raise ValueError('Некорректный переключатель историй')
    return {key: values[key] for key in DEFAULT}


def clean(form):
    """Validate the role-guarded panel form; authorization belongs to the caller."""
    if form.get('present_siyai_stories') != '1':
        return {}
    values = {key: form.get('siyai_stories_' + key, value) for key, value in DEFAULT.items()}
    for key in ('enabled', 'memes'):
        values[key] = str(values[key]) in ('1', 'on', 'true')
    return {KEY: _validated(values)}


def current():
    """Panel settings plus the last scheduler outcome; no network requests."""
    stored = settings_store.get(KEY) or {}
    try:
        cfg = _validated(stored)
    except (TypeError, ValueError):
        cfg = DEFAULT.copy()
        status = _status('blocked', 'Некорректные настройки историй')
    else:
        state, _ = _read_state()
        status = state.get('last', _status('waiting', 'Ожидает первой проверки'))
        if not cfg['enabled']:
            status = _status('disabled', 'Истории выключены')
        elif state.get('active_until', 0) <= time.time() and status['status'] == 'publishing':
            status = _status('blocked', 'Telegram не подтвердил публикацию. Повтора этой истории не будет.')
    return {**cfg, 'audience': 'contacts', **status}


def _status(status, message, story_id=None):
    return dict(status=status, message=message, story_id=story_id)


def _read_state():
    with SessionLocal() as s:
        row = s.get(Setting, STATE)
        return (json.loads(row.value), row.value) if row else ({}, None)


def _save_state(state, previous):
    """Compare-and-swap, including initial creation; overlapping workers cannot both reserve."""
    value = json.dumps(state, ensure_ascii=False, sort_keys=True)
    with SessionLocal() as s:
        if previous is None:
            s.add(Setting(key=STATE, value=value))
        elif not s.execute(update(Setting).where(Setting.key == STATE, Setting.value == previous)
                           .values(value=value)).rowcount:
            return False
        try:
            s.commit()
        except IntegrityError:
            return False
    return True


def _news_url(raw):
    if not raw or len(raw) > 420 or not raw.isascii() or any(c.isspace() or ord(c) < 32 for c in raw):
        return None
    try:
        p = urlsplit(raw)
    except ValueError:
        return None
    if p.scheme != 'https' or p.netloc not in ('sysat.by', 'www.sysat.by'):
        return None
    if not re.fullmatch(r'/news/[a-zA-Z0-9_%.-]+/?', p.path):
        return None
    slug = p.path.strip('/').split('/')[-1]
    if slug in ('.', '..') or '%' in slug:  # published WordPress slugs are transliterated
        return None
    return urlunsplit(('https', 'sysat.by', '/news/' + slug + '/', '', ''))


@dataclass(frozen=True)
class Story:
    key: str
    caption: str
    kind: str
    url: str = ""
    short_url: str = ""


def parse_feed(data, now):
    """Read RSS titles/dates only; never use embedded media, descriptions, or external links."""
    if len(data) > MAX_FEED_BYTES or b'\0' in data or re.search(rb'<!\s*(DOCTYPE|ENTITY)', data, re.I):
        raise ValueError('Недопустимый XML')
    root = ET.fromstring(data)
    channel = root.find('channel') if root.tag == 'rss' else None
    if channel is None:
        raise ValueError('Ожидалась официальная RSS-лента')
    news = []
    for item in channel.findall('item')[:100]:
        url = _news_url(item.findtext('link'))
        title = ' '.join(unescape(item.findtext('title') or '').split())
        # Strip invisible formatting characters that could misrepresent the caption's link.
        title = re.sub(r'[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]', '', title)
        if not url or not title:
            continue
        try:
            published = parsedate_to_datetime(item.findtext('pubDate') or '')
        except (ValueError, OverflowError, TypeError):
            continue
        if published.tzinfo is None or not now - dt.timedelta(days=30) <= published <= now:
            continue
        guid = item.findtext('guid') or ''
        short_url = guid if re.fullmatch(r'https://sysat\.by/\?p=[1-9][0-9]{0,11}', guid) else ''
        key = 'news:' + hashlib.sha256(url.encode()).hexdigest()
        news.append((published, Story(key, title, 'news', url, short_url)))
    return [story for _, story in sorted(news, key=lambda row: row[0], reverse=True)]


def fetch_news(now):
    # No redirects, proxies from the environment, off-site calls or article scraping.
    with httpx.Client(follow_redirects=False, trust_env=False, timeout=8) as client:
        with client.stream('GET', SOURCE, headers={'Accept': 'application/rss+xml, application/xml, text/xml',
                                                  'Accept-Encoding': 'identity'}) as response:
            response.raise_for_status()
            if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                raise ValueError('Неожиданное кодирование RSS')
            buf = bytearray()
            cutoff = time.monotonic() + 12
            for chunk in response.iter_raw(chunk_size=16384):
                buf.extend(chunk)
                if len(buf) > MAX_FEED_BYTES or time.monotonic() > cutoff:
                    raise ValueError('RSS превышает лимит чтения')
    return parse_feed(bytes(buf), now)


def _verified_short_url(story):
    if not story.short_url:
        return None
    try:
        response = httpx.head(story.short_url, follow_redirects=False, trust_env=False, timeout=5)
    except httpx.HTTPError:
        return None
    if response.status_code in (301, 302, 303, 307, 308) and _news_url(response.headers.get('location')) == story.url:
        return story.short_url
    return None


def _caption(story):
    if story.kind == 'meme':
        return story.caption
    lead = 'Новости SYSAT.BY\n'
    url = story.url
    if len(lead + story.caption + '\nИсточник: ' + url) > 200:
        url = _verified_short_url(story) or url
    cite = '\nИсточник: ' + url
    available = 200 - len(lead) - len(cite)
    if available < min(48, len(story.caption)):
        raise ValueError('Не удалось уместить цитату с проверенной ссылкой в историю Telegram')
    raw_title = story.caption.encode('utf-16-le')
    title = story.caption
    if len(raw_title) > available * 2:
        title = raw_title[:2 * (available - 1)].decode('utf-16-le', 'ignore').rstrip() + '…'
    return lead + title + cite


_MEMES = (
    'Когда тест прошёл с первого раза: перепроверяешь, точно ли запустился именно этот тест.',
    'Когда оставила понятный комментарий к коду: Сияй из будущего говорит спасибо.',
    'Когда документация совпала с реальностью: маленький праздник инженерной команды.',
)


def _meme(local):
    year, week, _ = local.isocalendar()
    return Story(f'meme:{year}-{week:02}', 'Шутка от Сияй · не новость\n' + _MEMES[week % len(_MEMES)], 'meme')


def _image(story):
    """Generate original abstract art locally. ffmpeg is already a runtime dependency."""
    width, height = 720, 1280
    colors = ((23, 53, 87), (26, 148, 142)) if story.kind == 'news' else ((73, 42, 97), (204, 90, 106))
    start, end = colors
    rows = []
    for y in range(height):
        color = bytes(a + (b - a) * y // (height - 1) for a, b in zip(start, end))
        if height // 3 <= y < height // 3 + 12 or height * 2 // 3 <= y < height * 2 // 3 + 12:
            edge = width // 6
            rows.append(color * edge + b'\xf6\xd5\x94' * (width - 2 * edge) + color * edge)
        else:
            rows.append(color * width)
    ppm = f'P6\n{width} {height}\n255\n'.encode() + b''.join(rows)
    return subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'image2pipe',
                           '-vcodec', 'ppm', '-i', 'pipe:0', '-frames:v', '1', '-threads', '1',
                           '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1'], input=ppm,
                          capture_output=True, check=True, timeout=12).stdout


def _quiet(cfg, local):
    start, end = _hour(cfg['quiet_from']), _hour(cfg['quiet_to'])
    hour = local.time()
    return start <= hour < end if start <= end else (hour >= start or hour < end)


def _zone():
    try:
        return ZoneInfo(config.TIMEZONE)
    except (ValueError, KeyError):
        return ZoneInfo('Europe/Minsk')


def _note(state, version, status, message, retry_at=0):
    outcome = _status(status, message)
    if outcome != state.get('last') or retry_at:
        state.update(last=outcome, retry_at=retry_at)
        _save_state(state, version)
    return outcome


def _tick(now, clock, stop_event):
    def stopped():
        return stop_event is not None and stop_event.is_set()

    stopped_result = _status('stopped', 'Планировщик историй остановлен')
    if stopped():
        return stopped_result
    try:
        cfg = _validated(settings_store.get(KEY) or {})
    except (TypeError, ValueError):
        return _status('blocked', 'Некорректные настройки историй')
    if not cfg['enabled']:
        return _status('disabled', 'Истории выключены')
    state, version = _read_state()
    stamp = now.timestamp()
    local = now.astimezone(_zone())
    if state.get('active_until', 0) > stamp:
        return state['last']
    if state.get('last', {}).get('status') == 'publishing':
        # A crashed worker may have sent the story. Preserve the durable reservation and do not replay it.
        return _note(state, version, 'blocked', 'Telegram не подтвердил публикацию. Повтора этой истории не будет.', stamp + 600)
    if state.get('retry_at', 0) > stamp:
        return state['last']
    if _quiet(cfg, local):
        return _note(state, version, 'quiet', 'Тихие часы историй')
    events = state.get('events', {})
    day = local.date()
    if sum(dt.datetime.fromtimestamp(t, _zone()).date() == day for t in events.values()) >= cfg['daily_cap']:
        return _note(state, version, 'daily_cap', 'Суточный лимит историй достигнут')
    if events and max(events.values()) + cfg['cadence_minutes'] * 60 > stamp:
        return _status('cadence', 'Ожидает следующего интервала публикации')
    try:
        userbot.story_account_ready()
    except userbot.StoryBlocked as exc:
        if stopped():
            return stopped_result
        return _note(state, version, 'blocked', str(exc), stamp + exc.retry_after)
    if stopped():
        return stopped_result
    try:
        news = fetch_news(now)
    except (httpx.HTTPError, ET.ParseError, ValueError):
        if stopped():
            return stopped_result
        return _note(state, version, 'blocked', 'Лента SYSAT.BY недоступна или не читается. Ничего не опубликовано.', stamp + 900)
    if stopped():
        return stopped_result
    story = next((item for item in news if item.key not in events), None)
    if not story and cfg['memes'] and news:
        meme = _meme(local)
        if meme.key not in events:
            story = meme
    if not story:
        return _note(state, version, 'no_news', 'Нет новых подтверждённых новостей SYSAT.BY', stamp + 1800)
    try:
        caption = _caption(story)
        media = _image(story)
    except (ValueError, OSError, subprocess.SubprocessError):
        if stopped():
            return stopped_result
        log.warning('Could not prepare a cited story', exc_info=True)
        return _note(state, version, 'blocked', 'Не удалось подготовить историю с проверенной ссылкой и своим изображением.', stamp + 900)
    # Do not publish a draft prepared under settings that an operator has since changed.
    try:
        latest = _validated(settings_store.get(KEY) or {})
    except (TypeError, ValueError):
        latest = None
    if latest != cfg:
        return _status('settings_changed', 'Настройки обновились. История не опубликована.')
    dispatch_time = clock()
    dispatch_end = (dispatch_time + dt.timedelta(seconds=45)).astimezone(_zone())
    if dispatch_end.date() != day or _quiet(cfg, dispatch_time.astimezone(_zone())) or _quiet(cfg, dispatch_end):
        return _note(state, version, 'quiet', 'Начинаются тихие часы историй или смена суток')
    if stopped():
        return stopped_result
    # Durable reservation before SendStory. Unknown outcomes count against the cap and are never auto-retried.
    stamp = dispatch_time.timestamp()
    state.update(events={**events, story.key: stamp}, active_until=stamp + 600,
                 last=_status('publishing', 'Публикация ожидает подтверждения Telegram'), retry_at=0)
    if not _save_state(state, version):
        return _status('busy', 'Другой процесс проверяет истории')
    state, version = _read_state()
    random_id = int.from_bytes(hashlib.sha256(story.key.encode()).digest()[:8], 'big', signed=True) or 1
    if stopped():
        # The reservation is durable, but we have not called Telegram. Release it for a later generation.
        state['events'].pop(story.key, None)
        state.update(last=stopped_result, retry_at=0, active_until=0)
        _save_state(state, version)
        return stopped_result
    try:
        story_id = userbot.publish_story(media, caption, random_id=random_id)
        if type(story_id) is not int or story_id <= 0:
            raise RuntimeError('Telegram did not return a story ID')
    except userbot.StoryBlocked as exc:
        state['events'].pop(story.key, None)  # a definite rejection, safe to retry after backoff
        result, retry_at = _status('blocked', str(exc)), stamp + exc.retry_after
    except Exception:  # any ambiguity after dispatch is not success and cannot be retried safely
        log.warning('Telegram story did not receive a matching confirmation', exc_info=True)
        result = _status('blocked', 'Telegram не подтвердил публикацию. Повтора этой истории не будет.')
        retry_at = stamp + 600
    else:
        result, retry_at = _status('published', 'Telegram подтвердил публикацию истории', story_id), 0
    state.update(last=result, retry_at=retry_at, active_until=0)
    _save_state(state, version)
    return result


def tick(now=None, *, _stop_event=None):
    """One scheduling pass; never bypasses safety, timing, or durable deduplication."""
    def clock():
        return now if now is not None else dt.datetime.now(UTC)

    started = clock()
    if started.utcoffset() is None:
        raise ValueError('Tick time must include a time zone')
    if not _tick_lock.acquire(blocking=False):
        return _status('busy', 'Другой процесс проверяет истории')
    try:
        return _tick(started, clock, _stop_event)
    finally:
        _tick_lock.release()


def _loop():
    global _thread
    while True:
        with _thread_lock:
            stop_event = _requested_stop
            if stop_event is None:
                # Retire under the same lock as start(): a restart cannot be lost between this check and exit.
                _thread = None
                return
        while not stop_event.is_set():
            try:
                tick(_stop_event=stop_event)
            except Exception:
                log.exception('Siyai Stories scheduler pass failed')
            stop_event.wait(60)
        # If start() arrived meanwhile, the same thread adopts the new generation only after the old tick returns.


def start():
    """Request one scheduler without waiting for the previous generation's in-flight check."""
    global _thread, _requested_stop
    with _thread_lock:
        if _requested_stop is None:
            _requested_stop = threading.Event()
        if _thread is not None:
            return
        _thread = threading.Thread(target=_loop, name='siyai-stories', daemon=True)
        try:
            _thread.start()
        except Exception:
            _thread = _requested_stop = None
            raise


def stop():
    """Cancel future checks and preparation; a request already dispatched cannot be rolled back."""
    global _requested_stop
    with _thread_lock:
        if _requested_stop is not None:
            _requested_stop.set()
            _requested_stop = None
