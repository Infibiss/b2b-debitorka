"""Errors and alerts for the team: kept in the database and sent to a Telegram topic.

Same problem, same key: it is counted, and Telegram hears about it once and then again only after
REPEAT_HOURS, so a failing page cannot flood the chat. Nothing personal leaves the server: an alert carries
the kind of error, where it happened (route template, file and line) and a count — never request bodies,
error texts with user data or tokens. Without TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID alerts stay in the
database only.

Relay: the VM in Yandex Cloud cannot open api.telegram.org, so every message also waits in monitoring_outbox.
The outside uptime job on GitHub (.github/workflows/uptime.yml) reads the queue every 10 minutes and forwards
it. It proves itself with a key derived from the bot token (HMAC), which both sides already hold; nothing new
is shared. The host health check puts its messages into the same queue.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
import traceback
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from .models import Input

REPEAT_HOURS = 6
SCHEMA = '''
CREATE TABLE IF NOT EXISTS monitoring_events (
 key TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL DEFAULT 1,
 first_at TEXT NOT NULL, last_at TEXT NOT NULL, notified_at TEXT
);
CREATE TABLE IF NOT EXISTS monitoring_outbox (
 id TEXT PRIMARY KEY, text TEXT NOT NULL, created_at TEXT NOT NULL, delivered_at TEXT
)
'''
OUTBOX_LIMIT = 200
ROOT = Path(__file__).resolve().parents[1]


def initialize_schema(connection):
    for statement in SCHEMA.split(';'):
        if statement.strip():
            connection.execute(statement)


def relay_key():
    """The relay's key: HMAC of a fixed label with the bot token. None when there is nothing to relay."""
    from .ai_provider import offline
    token = os.getenv('TELEGRAM_BOT_TOKEN')
    if not token or offline():
        return None
    return hmac.new(token.encode(), b'mandato-monitoring-relay', hashlib.sha256).hexdigest()


def queue(config, text):
    """Keep the message for the relay; returns its id, or None when relaying is off or the queue is full."""
    from .database import database
    if not relay_key():
        return None
    import secrets
    key = secrets.token_hex(8)
    with database(config, write=True) as c:
        if c.execute('SELECT COUNT(*) AS n FROM monitoring_outbox WHERE delivered_at IS NULL').fetchone()['n'] >= OUTBOX_LIMIT:
            return None
        c.execute('INSERT INTO monitoring_outbox(id,text,created_at) VALUES(?,?,?)', (key, text[:3900], now()))
    return key


def delivered(config, ids):
    from .database import database
    with database(config, write=True) as c:
        for key in ids:
            c.execute('UPDATE monitoring_outbox SET delivered_at=? WHERE id=? AND delivered_at IS NULL', (now(), key))


def dispatch(config, text):
    """Queue for the relay, then try Telegram directly; a direct success takes it off the queue."""
    try:
        key = queue(config, text)
    except Exception:
        logging.getLogger('mandato').warning('Monitoring message not queued')
        key = None
    sent = send(text)
    if sent and key:
        delivered(config, [key])
    return sent or bool(key)


def configured():
    """Telegram is a public service: the closed perimeter (MANDATO_OFFLINE) keeps alerts in the database only."""
    from .ai_provider import offline
    return bool(os.getenv('TELEGRAM_BOT_TOKEN') and os.getenv('TELEGRAM_CHAT_ID')) and not offline()


def send(text):
    """One message to the team topic. Failures are logged, never raised: monitoring must not break the app."""
    if not configured():
        return False
    body = dict(chat_id=os.environ['TELEGRAM_CHAT_ID'], text=text[:3900], disable_web_page_preview=True)
    if os.getenv('TELEGRAM_THREAD_ID'):
        body['message_thread_id'] = int(os.environ['TELEGRAM_THREAD_ID'])
    request = urllib.request.Request(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                                     data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200
    except Exception:  # The token must never reach a log line, so only the error type is kept.
        logging.getLogger('mandato').warning('Telegram alert not delivered')
        return False


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def record(config, kind, title, detail='', key=None):
    """Count the event; return True when the team should hear about it now."""
    from .database import database
    key = key or hashlib.sha256(f'{kind}|{title}'.encode()).hexdigest()[:32]
    stamp = now()
    with database(config, write=True) as c:
        row = c.execute('SELECT * FROM monitoring_events WHERE key=?', (key,)).fetchone()
        if not row:
            c.execute('INSERT INTO monitoring_events(key,kind,title,detail,count,first_at,last_at,notified_at) VALUES(?,?,?,?,1,?,?,?)',
                      (key, kind, title[:300], detail[:2000], stamp, stamp, stamp))
            return True, 1
        due = not row['notified_at'] or datetime.fromisoformat(row['notified_at']) < datetime.now(timezone.utc) - timedelta(hours=REPEAT_HOURS)
        c.execute('UPDATE monitoring_events SET count=count+1,last_at=?,detail=?,notified_at=CASE WHEN ? THEN ? ELSE notified_at END WHERE key=?',
                  (stamp, detail[:2000], int(due), stamp, key))
        return due, row['count'] + 1


def alert(config, kind, title, detail='', key=None, *, background=True):
    """Record and, if due, send. The send runs in the background so a request never waits for Telegram."""
    try:
        due, count = record(config, kind, title, detail, key)
    except Exception:
        logging.getLogger('mandato').warning('Monitoring event not recorded')
        due, count = True, 1
    if not due:
        return False
    site = os.getenv('APP_URL', 'mandato.ru').replace('https://', '').rstrip('/')
    text = f'Mandato · {site}\n{title}' + (f'\n{detail}' if detail else '') + (f'\nПовторов: {count}' if count > 1 else '')
    if background:
        threading.Thread(target=dispatch, args=(config, text), daemon=True).start()
        return True
    return dispatch(config, text)


def where(error):
    """The innermost frame inside our own code: file and line, without values."""
    frames = [frame for frame in traceback.extract_tb(error.__traceback__) if str(ROOT) in frame.filename and 'site-packages' not in frame.filename]
    frame = frames[-1] if frames else None
    return f'{Path(frame.filename).relative_to(ROOT).as_posix()}:{frame.lineno} {frame.name}' if frame else 'вне кода Mandato'


def server_error(config, request: Request, error, code):
    route = request.scope.get('route')
    path = getattr(route, 'path', None) or request.url.path
    title = f'Ошибка сервера: {type(error).__name__}'
    detail = f'{request.method} {path}\n{where(error)}\nКод для клиента: {code}'
    alert(config, 'server', title, detail, key=hashlib.sha256(f'server|{type(error).__name__}|{where(error)}'.encode()).hexdigest()[:32])


class ClientError(Input):
    message: Annotated[str, Field(max_length=300)]
    source: Annotated[str, Field(max_length=300)] = ''
    line: Annotated[int, Field(ge=0, le=10_000_000)] = 0
    page: Annotated[str, Field(max_length=120)] = ''


class Queued(Input):
    text: Annotated[str, Field(min_length=1, max_length=3000)]


class Ack(Input):
    ids: Annotated[list[Annotated[str, Field(max_length=40)]], Field(max_length=50)]


def relay_only(request: Request):
    key, given = relay_key(), request.headers.get('x-relay-key', '')
    if not key or not given or not hmac.compare_digest(key, given):
        raise HTTPException(404, 'Не найдено')


def create_router(ctx):
    router = APIRouter(prefix='/api/monitoring', tags=['monitoring'])

    @router.get('/outbox', dependencies=[Depends(relay_only)])
    def outbox():
        """Messages the relay still has to deliver, oldest first; anything older than two days is dropped."""
        from .database import database
        since = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec='seconds')
        with database(ctx.config) as c:
            rows = c.execute('SELECT id,text FROM monitoring_outbox WHERE delivered_at IS NULL AND created_at>? ORDER BY created_at,id LIMIT 20', (since,)).fetchall()
        return dict(items=[dict(row) for row in rows])

    @router.post('/outbox/ack', status_code=204, dependencies=[Depends(relay_only)])
    def outbox_ack(data: Ack):
        delivered(ctx.config, data.ids)

    @router.post('/outbox', status_code=204, dependencies=[Depends(relay_only)])
    def outbox_add(data: Queued):
        """The host health check cannot reach Telegram either: its messages join the same queue."""
        queue(ctx.config, data.text)

    @router.post('/client-error', status_code=204)
    def client_error(data: ClientError, user=Depends(ctx.get_user)):
        """A script error in someone's browser. Only the error, the script file and the section go out."""
        from .database import database
        since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec='seconds')
        with database(ctx.config) as c:
            recent = c.execute("SELECT COUNT(*) AS n FROM monitoring_events WHERE kind='client' AND first_at>?", (since,)).fetchone()['n']
        if recent >= 20:  # Many different browser errors in an hour: one alert is enough, the rest wait in the database.
            return
        script = data.source.rsplit('/', 1)[-1].split('?', 1)[0][:80]
        section = data.page.split('?', 1)[0][:60]
        title = 'Ошибка в браузере: ' + ' '.join(data.message.split())[:160]
        alert(ctx.config, 'client', title, f'{script}:{data.line} · {section}',
              key=hashlib.sha256(f'client|{data.message[:160]}|{script}'.encode()).hexdigest()[:32])

    return router
