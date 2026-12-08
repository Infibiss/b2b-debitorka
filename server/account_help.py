"""Service mail recovery and operator-assisted tenant mail setup."""
import hashlib
import json
import logging
import os
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator

from .models import Input, Login, valid_email

SCHEMA = '''
CREATE TABLE IF NOT EXISTS password_resets (
 token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 expires_at TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS password_resets_user ON password_resets(user_id,created_at);
CREATE TABLE IF NOT EXISTS email_tokens (
 token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 email TEXT NOT NULL, expires_at TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS email_confirmations (
 user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, email TEXT NOT NULL, confirmed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_setup_requests (
 tenant_id TEXT PRIMARY KEY REFERENCES tenants(id), id TEXT NOT NULL UNIQUE,
 email TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
 created_by TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_setup_assignments (
 request_id TEXT PRIMARY KEY REFERENCES mail_setup_requests(id),
 owner TEXT NOT NULL DEFAULT '', verified_at TEXT, verification_reference TEXT NOT NULL DEFAULT ''
);
'''


def initialize_schema(connection):
    for statement in SCHEMA.split(';'):
        if statement.strip():
            connection.execute(statement)


class RecoveryRequest(Input):
    email: str = Field(max_length=254)

    @field_validator('email')
    @classmethod
    def mailbox(cls, value):
        return valid_email(value)


class ConfirmEmail(Input):
    token: str = Field(min_length=32, max_length=128)


class ChangePassword(Input):
    model_config = Login.model_config
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class ResetPassword(Input):
    model_config = Login.model_config
    token: str = Field(min_length=32, max_length=128)
    password: str = Field(min_length=12, max_length=128)


def recovery_configured():
    return bool(os.getenv('AUTH_SMTP_HOST') and os.getenv('AUTH_SMTP_FROM'))


def send_recovery(email, link):
    send_service_mail(email, 'Восстановление доступа к Mandato',
                      f'Для смены пароля откройте ссылку в течение 30 минут:\n{link}\n\nЕсли вы не запрашивали смену пароля, проигнорируйте письмо.')


def send_confirmation(email, link):
    send_service_mail(email, 'Подтвердите почту в Mandato',
                      f'Чтобы подтвердить адрес для входа в Mandato, откройте ссылку в течение 3 дней:\n{link}\n\nЕсли вы не регистрировались, проигнорируйте письмо.')


def email_confirmed(connection, user_id, email):
    row = connection.execute('SELECT email FROM email_confirmations WHERE user_id=?', (user_id,)).fetchone()
    return bool(row and row['email'] == email)


def mark_confirmed(connection, user_id, stamp):
    row = connection.execute('SELECT email FROM users WHERE id=?', (user_id,)).fetchone()
    if row:
        connection.execute('INSERT INTO email_confirmations(user_id,email,confirmed_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET email=excluded.email,confirmed_at=excluded.confirmed_at', (user_id, row['email'], stamp))


def log_mail_failure(purpose, error):
    # SMTP replies may contain credentials, recipient addresses or the message itself.
    logging.getLogger(__name__).warning("Service mail failed: %s, %s, SMTP code %s",
                                        purpose, type(error).__name__, getattr(error, 'smtp_code', None))


def queue_confirmation(config, user_id):
    """Return False if service mail is unavailable, True on submission or a recent request."""
    if not recovery_configured() or not config.app_url:
        return False
    from .database import database
    now = datetime.now(timezone.utc)
    with database(config, write=True) as c:
        user = c.execute('SELECT id,email FROM users WHERE id=?', (user_id,)).fetchone()
        if not user:
            return False
        if email_confirmed(c, user['id'], user['email']):
            return True
        if c.execute('SELECT token_hash FROM email_tokens WHERE user_id=? AND created_at>?', (user_id, (now - timedelta(minutes=1)).isoformat())).fetchone():
            return True
        token = secrets.token_urlsafe(48)
        hashed = hashlib.sha256(token.encode()).hexdigest()
        c.execute('DELETE FROM email_tokens WHERE expires_at<=?', (now.isoformat(),))
        c.execute('INSERT INTO email_tokens VALUES(?,?,?,?,?)', (hashed, user_id, user['email'], (now + timedelta(days=3)).isoformat(), now.isoformat()))
    try:
        send_confirmation(user['email'], config.app_url.rstrip('/') + '/app#confirm=' + token)
    except (OSError, smtplib.SMTPException, ValueError) as error:
        log_mail_failure('confirmation', error)
        with database(config, write=True) as c:
            c.execute('DELETE FROM email_tokens WHERE token_hash=?', (hashed,))
        return False
    return True


def send_service_mail(email, subject, body):
    mail = EmailMessage()
    mail['Subject'] = subject
    mail['From'] = os.environ['AUTH_SMTP_FROM']
    mail['To'] = email
    mail['Date'] = formatdate(usegmt=True)
    mail['Message-ID'] = make_msgid(domain=mail['From'].addresses[0].domain)
    mail.set_content(body)
    use_ssl = os.getenv('AUTH_SMTP_USE_SSL', 'false').lower() == 'true'
    cls = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
    kwargs = {'timeout': 15}
    if use_ssl:
        kwargs['context'] = ssl.create_default_context()
    with cls(os.environ['AUTH_SMTP_HOST'], int(os.getenv('AUTH_SMTP_PORT', '465' if use_ssl else '587')), **kwargs) as smtp:
        if not use_ssl:
            smtp.starttls(context=ssl.create_default_context())
        if os.getenv('AUTH_SMTP_USER'):
            smtp.login(os.environ['AUTH_SMTP_USER'], os.getenv('AUTH_SMTP_PASSWORD', ''))
        if smtp.send_message(mail):
            raise smtplib.SMTPException('Recipient rejected')


def create_router(ctx):
    router = APIRouter(prefix='/api')

    @router.get('/auth/help')
    def help_settings():
        address = os.getenv('SUPPORT_EMAIL', '')
        try:
            address = valid_email(address) if address else ''
        except ValueError:
            address = ''
        return {'recovery_available': recovery_configured() and bool(ctx.config.app_url), 'support_email': address}

    def deliver_recovery(email):
        # Background work keeps the public response identical for known/unknown addresses.
        with ctx.database(ctx.config, write=True) as c:
            user = c.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()
            if not user:
                return
            recent = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            if c.execute('SELECT token_hash FROM password_resets WHERE user_id=? AND created_at>?', (user['id'], recent)).fetchone():
                return
            token = secrets.token_urlsafe(48)
            hashed = hashlib.sha256(token.encode()).hexdigest()
            c.execute('DELETE FROM password_resets WHERE expires_at<=?', (ctx.now(),))
            c.execute('INSERT INTO password_resets VALUES(?,?,?,?)', (hashed, user['id'], (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(), ctx.now()))
        try:
            send_recovery(email, ctx.config.app_url.rstrip('/') + '/app#reset=' + token)
        except (OSError, smtplib.SMTPException, ValueError) as error:
            log_mail_failure('recovery', error)
            with ctx.database(ctx.config, write=True) as c:
                c.execute('DELETE FROM password_resets WHERE token_hash=?', (hashed,))

    @router.post('/auth/recovery', status_code=202)
    def recover(data: RecoveryRequest, tasks: BackgroundTasks):
        if not recovery_configured() or not ctx.config.app_url:
            ctx.problem(503, 'Сервис восстановления пока не подключён. Обратитесь к администратору вашей организации через раздел помощи.')
        tasks.add_task(deliver_recovery, data.email)
        return {'detail': 'Если аккаунт существует, письмо со ссылкой придёт на указанный адрес. Проверьте также папку «Спам». Ссылка действует 30 минут.'}

    @router.post('/auth/reset-password')
    def reset_password(data: ResetPassword):
        from .main import PASSWORDS, COOKIE_NAME
        hashed = hashlib.sha256(data.token.encode()).hexdigest()
        # Hash before acquiring the write lock. Consumption and revocation are atomic.
        password_hash = PASSWORDS.hash(data.password)
        with ctx.database(ctx.config, write=True) as c:
            row = c.execute('DELETE FROM password_resets WHERE token_hash=? AND expires_at>? RETURNING user_id', (hashed, ctx.now())).fetchone()
            if not row:
                ctx.problem(400, 'Ссылка недействительна или истекла. Запросите новую.')
            c.execute('UPDATE users SET password_hash=? WHERE id=?', (password_hash, row['user_id']))
            c.execute('DELETE FROM sessions WHERE user_id=?', (row['user_id'],))
            c.execute('DELETE FROM password_resets WHERE user_id=?', (row['user_id'],))
            # The link arrived in the mailbox, so the address is confirmed too.
            mark_confirmed(c, row['user_id'], ctx.now())
        response = Response(status_code=204)
        response.delete_cookie(COOKIE_NAME, path='/', secure=ctx.config.secure_cookies, httponly=True, samesite='lax')
        return response

    @router.post('/auth/password')
    def change_password(data: ChangePassword, request: Request, user=Depends(ctx.get_user)):
        from argon2.exceptions import VerificationError
        from .main import PASSWORDS, COOKIE_NAME, digest
        if data.new_password == data.current_password:
            ctx.problem(422, 'Новый пароль совпадает с текущим')
        with ctx.database(ctx.config) as c:
            stored = c.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()['password_hash']
        try:
            valid = PASSWORDS.verify(stored, data.current_password)
        except VerificationError:
            valid = False
        if not valid:
            ctx.problem(403, 'Текущий пароль указан неверно')
        password_hash = PASSWORDS.hash(data.new_password)
        with ctx.database(ctx.config, write=True) as c:
            c.execute('UPDATE users SET password_hash=? WHERE id=? AND password_hash=?', (password_hash, user['id'], stored))
            # Other devices sign in again; this one stays signed in.
            c.execute('DELETE FROM sessions WHERE user_id=? AND token_hash!=?', (user['id'], digest(request.cookies.get(COOKIE_NAME, ''))))
            c.execute('DELETE FROM password_resets WHERE user_id=?', (user['id'],))
        return {'detail': 'Пароль изменён. На других устройствах нужно войти заново'}

    @router.post('/auth/confirm-email')
    def confirm_email(data: ConfirmEmail):
        hashed = hashlib.sha256(data.token.encode()).hexdigest()
        with ctx.database(ctx.config, write=True) as c:
            row = c.execute('DELETE FROM email_tokens WHERE token_hash=? AND expires_at>? RETURNING user_id,email', (hashed, ctx.now())).fetchone()
            current = c.execute('SELECT email FROM users WHERE id=?', (row['user_id'],)).fetchone() if row else None
            if not row or not current or current['email'] != row['email']:
                ctx.problem(400, 'Ссылка недействительна или истекла. Запросите новую в кабинете')
            mark_confirmed(c, row['user_id'], ctx.now())
            # The link proves the mailbox: open the workspace right away.
            from .main import create_session
            user = c.execute('SELECT u.*,t.company FROM users u JOIN tenants t ON t.id=u.tenant_id WHERE u.id=?', (row['user_id'],)).fetchone()
            response = create_session(c, dict(user), ctx.config)
            body = json.loads(response.body) | {'detail': 'Почта подтверждена'}
            confirmed = JSONResponse(body)
            for header, value in response.raw_headers:
                if header == b'set-cookie':
                    confirmed.raw_headers.append((header, value))
            return confirmed

    @router.post('/auth/confirm-email/send', status_code=202)
    def resend_confirmation(tasks: BackgroundTasks, user=Depends(ctx.get_user)):
        if not recovery_configured() or not ctx.config.app_url:
            ctx.problem(503, 'Отправка служебных писем пока не подключена')
        tasks.add_task(queue_confirmation, ctx.config, user['id'])
        return {'detail': 'Письмо со ссылкой отправлено. Проверьте также папку «Спам»'}

    @router.get('/mail/setup')
    def mail_setup(user=Depends(ctx.get_user)):
        from .main import smtp_configuration
        with ctx.database(ctx.config) as c:
            row = c.execute('SELECT r.id,r.email,r.status,r.note,r.created_at,r.updated_at,a.owner,a.verified_at,a.verification_reference FROM mail_setup_requests r LEFT JOIN mail_setup_assignments a ON a.request_id=r.id WHERE r.tenant_id=?', (user['tenant_id'],)).fetchone()
        return {'connected': smtp_configuration(user['tenant_id']), 'request': dict(row) if row else None, 'can_request': user['role'] == 'manager'}

    @router.post('/mail/setup', status_code=201)
    def request_setup(data: RecoveryRequest, user=Depends(ctx.get_user)):
        if user['role'] != 'manager':
            ctx.problem(403, 'Подключение почты запрашивает руководитель')
        with ctx.database(ctx.config, write=True) as c:
            stamp = ctx.now()
            c.execute("INSERT INTO mail_setup_requests VALUES(?,?,?,'pending','',?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET email=excluded.email,status='pending',note='',updated_at=excluded.updated_at", (user['tenant_id'], ctx.identifier(), data.email, user['id'], stamp, stamp))
            row = c.execute('SELECT id FROM mail_setup_requests WHERE tenant_id=?', (user['tenant_id'],)).fetchone()
            c.execute("UPDATE mail_setup_assignments SET verified_at=NULL,verification_reference='' WHERE request_id=?", (row['id'],))
        return mail_setup(user)

    return router
