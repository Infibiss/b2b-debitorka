#!/usr/bin/env python3
"""Health of the Mandato server, reported to the team's Telegram topic.

Runs as root every 15 minutes (agentpay-health.timer). Checks: the site answers, containers are up,
disk space, the latest database backup, the deploy controller and the HTTPS certificate. A problem is
sent once, repeated every REPEAT_HOURS while it lasts, and «восстановлено» is sent when it clears.
Once a day at 09:00 Moscow time a short summary shows that monitoring itself is alive.

The bot token and chat come from /etc/agentpay/production.env (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
optional TELEGRAM_THREAD_ID). Without them the script only prints. Nothing personal is sent.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ENV_FILE = Path('/etc/agentpay/production.env')
STATE = Path('/var/lib/agentpay-health/state.json')
BACKUPS = Path('/var/backups/agentpay')
DEPLOY_STATE = Path('/var/lib/agentpay-cd/state.json')
OPERATOR_FLAG = Path('/opt/agentpay/deploy-needs-operator')
CERT = Path('/etc/agentpay/letsencrypt/live/mandato-domain/fullchain.pem')
SITE = 'https://mandato.ru'
CONTAINERS = ('agentpay-app-1', 'agentpay-proxy-1', 'agentpay-app-db-1')
REPEAT_HOURS = 6
DISK_LIMIT = 85
BACKUP_HOURS = 26
CERT_DAYS = 14


def settings():
    values = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                key, value = line.split('=', 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def send(config, text):
    token, chat = config.get('TELEGRAM_BOT_TOKEN'), config.get('TELEGRAM_CHAT_ID')
    print(text)
    if not token or not chat:
        return False
    body = dict(chat_id=chat, text=text[:3900], disable_web_page_preview=True)
    if config.get('TELEGRAM_THREAD_ID'):
        body['message_thread_id'] = int(config['TELEGRAM_THREAD_ID'])
    request = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage', data=json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            if response.status == 200:
                return True
    except Exception as error:  # The URL holds the token: only the error type is printed.
        print('Telegram not reachable from the server:', type(error).__name__, file=sys.stderr)
    # The VM cannot reach Telegram: the message joins the app's queue, the GitHub relay forwards it.
    key = hmac.new(token.encode(), b'mandato-monitoring-relay', hashlib.sha256).hexdigest()
    queued = urllib.request.Request(SITE + '/api/monitoring/outbox', data=json.dumps(dict(text=text[:3000])).encode(),
                                    headers={'Content-Type': 'application/json', 'X-Relay-Key': key, 'Origin': SITE})
    try:
        with urllib.request.urlopen(queued, timeout=20) as response:
            return response.status == 204
    except Exception as error:
        print('Message not queued either:', type(error).__name__, file=sys.stderr)
        return False


def check_site():
    try:
        with urllib.request.urlopen(SITE + '/api/health', timeout=20, context=ssl.create_default_context()) as response:
            body = json.loads(response.read() or b'{}')
            return None if response.status == 200 and body.get('status') == 'ok' else f'Сайт отвечает, но /api/health не в порядке: {response.status}'
    except Exception as error:
        return f'Сайт не отвечает: {type(error).__name__}'


def check_containers():
    try:
        output = subprocess.run(['docker', 'ps', '--format', '{{.Names}}\t{{.Status}}'], capture_output=True, text=True, timeout=30).stdout
    except Exception as error:
        return f'Docker не отвечает: {type(error).__name__}'
    running = dict(line.split('\t', 1) for line in output.splitlines() if '\t' in line)
    bad = [name for name in CONTAINERS if name not in running or 'unhealthy' in running[name] or not running[name].startswith('Up')]
    return ('Контейнеры не в порядке: ' + ', '.join(f"{name} ({running.get(name, 'не запущен')})" for name in bad)) if bad else None


def check_disk():
    usage = shutil.disk_usage('/')
    used = round(usage.used * 100 / usage.total)
    return (f'Диск заполнен на {used}% (свободно {usage.free // 1024**3} ГБ)' if used >= DISK_LIMIT else None), used


def check_backup():
    dumps = sorted(BACKUPS.glob('agentpay-*.dump'), key=lambda path: path.stat().st_mtime)
    if not dumps:
        return 'Нет ни одного бэкапа базы', None
    newest = dumps[-1]
    hours = (time.time() - newest.stat().st_mtime) / 3600
    if newest.stat().st_size == 0:
        return 'Последний бэкап базы пустой', hours
    return (f'Последний бэкап базы {hours:.0f} ч назад' if hours > BACKUP_HOURS else None), hours


def check_deploy():
    if OPERATOR_FLAG.exists():
        return 'Выкладка остановлена: нужен оператор (deploy-needs-operator)'
    if not DEPLOY_STATE.exists():
        return None
    state = json.loads(DEPLOY_STATE.read_text() or '{}')
    if state.get('failed_sha') and time.time() - state.get('at', time.time()) > 45 * 60:
        return f"Выкладка {state['failed_sha'][:7]} не удалась; сервер ждёт новый коммит в main или ручной повтор"
    return None


def check_cert():
    try:
        output = subprocess.run(['openssl', 'x509', '-enddate', '-noout', '-in', str(CERT)], capture_output=True, text=True, timeout=20).stdout
        end = datetime.strptime(output.strip().split('=', 1)[1], '%b %d %H:%M:%S %Y %Z').replace(tzinfo=timezone.utc)
    except Exception as error:
        return f'Не удалось прочитать сертификат: {type(error).__name__}', None
    days = (end - datetime.now(timezone.utc)).days
    return (f'Сертификат HTTPS истекает через {days} дн.' if days < CERT_DAYS else None), days


def main():
    config = settings()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    disk, used = check_disk()
    backup, backup_hours = check_backup()
    cert, cert_days = check_cert()
    problems = dict(site=check_site(), containers=check_containers(), disk=disk, backup=backup, deploy=check_deploy(), cert=cert)
    now = time.time()
    for key, problem in problems.items():
        known = state.get(key)
        if problem:
            if not known or now - known.get('notified', 0) > REPEAT_HOURS * 3600:
                send(config, f'Mandato · сервер\n{problem}')
                state[key] = dict(since=(known or {}).get('since', now), notified=now, text=problem)
        elif known:
            minutes = round((now - known['since']) / 60)
            send(config, f'Mandato · сервер\nВосстановлено: {known["text"]} (длилось около {minutes} мин.)')
            state.pop(key)
    moscow = datetime.now(timezone.utc).hour + 3
    today = datetime.now(timezone.utc).date().isoformat()
    if moscow % 24 == 9 and state.get('daily') != today:
        open_problems = [value['text'] for name, value in state.items() if isinstance(value, dict)]
        backup_text = f'бэкап {backup_hours:.0f} ч назад' if backup_hours is not None else 'бэкапа нет'
        cert_text = f'сертификат ещё {cert_days} дн.' if cert_days is not None else 'сертификат не прочитан'
        summary = (f'Mandato · сервер в порядке\nДиск {used}%, {backup_text}, {cert_text}'
                   if not open_problems else 'Mandato · сервер: открытые проблемы\n' + '\n'.join(open_problems))
        send(config, summary)
        state['daily'] = today
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))


if __name__ == '__main__':
    main()
