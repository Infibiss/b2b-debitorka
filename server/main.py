"""Mandato HTTP API. Run with: python -m uvicorn server.main:app."""
import asyncio
import csv
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import smtplib
import ssl
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from urllib.parse import urlsplit
from types import SimpleNamespace
import importlib

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import audit, monitoring
from .validation_messages import russian
from .account_help import email_confirmed, queue_confirmation, recovery_configured
from starlette.concurrency import run_in_threadpool
from .register_import import REGISTER_BODY_BYTES, REGISTER_PATHS, RegisterInput, parse_register, save_profile
from .business_time import business_today
from .database import Config, database, initialize
from . import llm, finance
from .agent_policy import provider_allowed
from .finance_imports import create_invoice, preview_changes
from .models import (ContactInput, DraftInput, InvoiceInput, Login, MessageInput,
                     PaymentInput, PromiseInput, Register, SettingsInput, StatusInput)

COOKIE_NAME = "mandato_session"


class ImmutableStatic(StaticFiles):
    """Build assets carry a content hash in their name, so browsers may keep them."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


PASSWORDS = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
DUMMY_HASH = PASSWORDS.hash("dummy-verification-password-never-a-user")
PUBLIC_MESSAGE = ("id", "invoice_id", "subject", "body", "status", "recipient", "source", "created_at")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def identifier():
    return str(uuid.uuid4())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def problem(code, detail):
    raise HTTPException(code, detail)


class GuardMiddleware:
    """Bounded body and process-local limits. Proxy must enforce distributed limits."""

    def __init__(self, app, config):
        self.app, self.config = app, config
        self.buckets = defaultdict(deque)
        self.lock = threading.Lock()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {key.decode("latin1").lower(): value.decode("latin1") for key, value in scope["headers"]}
        method, path = scope["method"], scope["path"]
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            if self.config.app_url and path != "/api/workflow/inbound":
                expected = urlsplit(self.config.app_url)
                supplied = urlsplit(headers.get("origin", ""))
                if (supplied.scheme, supplied.netloc) != (expected.scheme, expected.netloc):
                    return await JSONResponse({"detail": "Источник запроса не разрешён"}, 403)(scope, receive, send)
            try:
                declared = int(headers.get("content-length", "0"))
            except ValueError:
                return await JSONResponse({"detail": "Некорректный Content-Length"}, 400)(scope, receive, send)
            from .recovery_recognition import MAX_BODY_BYTES, UPLOAD_PATH
            from .org_documents import BODY_BYTES as ORG_BODY_BYTES, UPLOAD_PATH as ORG_UPLOAD_PATH
            from .portfolio import EVIDENCE_BODY_BYTES, EVIDENCE_UPLOAD
            body_limit = (MAX_BODY_BYTES if scope["path"] == UPLOAD_PATH else REGISTER_BODY_BYTES if scope["path"] in REGISTER_PATHS
                          else ORG_BODY_BYTES if scope["path"] == ORG_UPLOAD_PATH
                          else EVIDENCE_BODY_BYTES if EVIDENCE_UPLOAD.match(scope["path"]) else self.config.max_body_bytes)
            if declared > body_limit:
                return await JSONResponse({"detail": "Размер запроса превышает допустимый"}, 413)(scope, receive, send)
            chunks, size = [], 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                size += len(message.get("body", b""))
                if size > body_limit:
                    return await JSONResponse({"detail": "Размер запроса превышает допустимый"}, 413)(scope, receive, send)
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    break
            body = b"".join(chunks)
            delivered = False

            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            original_receive = replay
        else:
            original_receive = receive
        if path.startswith("/api/"):
            ip = (scope.get("client") or ("unknown",))[0]
            group = "demo" if path == "/api/demo" else "commercial" if path == "/api/commercial/requests" else "auth" if path in ("/api/auth/login", "/api/auth/register", "/api/auth/recovery", "/api/auth/reset-password", "/api/auth/confirm-email", "/api/auth/confirm-email/send", "/api/auth/password", "/api/workflow/invitations/accept") else "api"
            limit = 5 if group == "demo" else 15 if group in ("auth", "commercial") else 300
            key, clock = (ip, group), time.monotonic()
            with self.lock:
                # Remove stale keys as well as individual timestamps to bound memory.
                if len(self.buckets) > 10000:
                    self.buckets = defaultdict(deque, {k: v for k, v in self.buckets.items() if v and v[-1] > clock - 60})
                bucket = self.buckets[key]
                while bucket and bucket[0] <= clock - 60:
                    bucket.popleft()
                limited = len(bucket) >= limit
                if not limited:
                    bucket.append(clock)
            if limited:
                return await JSONResponse({"detail": "Слишком много запросов. Повторите через минуту."}, 429, headers={"Retry-After": "60"})(scope, receive, send)

        async def secured_send(message):
            if message["type"] == "http.response.start":
                response_headers = list(message.get("headers", []))
                response_headers.extend([
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(self), geolocation=()"),
                ])
                if path.startswith("/api/"):
                    response_headers.append((b"cache-control", b"no-store"))
                elif path.startswith("/assets/") and message.get("status") in (200, 304):
                    response_headers.append((b"cache-control", b"public, max-age=31536000, immutable"))
                if self.config.production:
                    response_headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message["headers"] = response_headers
            await send(message)

        await self.app(scope, original_receive, secured_send)


def event(connection, tenant_id, invoice_id, kind, title, detail=""):
    connection.execute(
        "INSERT INTO events(id,tenant_id,invoice_id,type,title,detail,created_at) VALUES(?,?,?,?,?,?,?)",
        (identifier(), tenant_id, invoice_id, kind, title, detail, now()),
    )


def invoice_row(connection, tenant_id, invoice_id):
    return finance.load_invoice(connection, tenant_id, invoice_id)


def invoice_view(row):
    return finance.view_invoice(row)


def contactable(row):
    if finance.balance(row) <= 0:
        problem(409, "Счёт оплачен: напоминание не требуется")
    if row["status"] in ("disputed", "paused"):
        problem(409, "Контакт приостановлен: сначала разрешите спор или снимите паузу")
    if row["counterparty_hold"] or not row["counterparty_contact_allowed"]:
        problem(409, "Контакт по контрагенту приостановлен или не разрешён")
    if row["counterparty_mandate_expires_on"] and row["counterparty_mandate_expires_on"] < str(business_today()):
        problem(409, "Срок разрешения на контакт истёк")
    if not row["email"]:
        problem(409, "Для письма необходим email контрагента")


def message_row(connection, tenant_id, message_id):
    row = connection.execute("SELECT * FROM messages WHERE id=? AND tenant_id=?", (message_id, tenant_id)).fetchone()
    if row is None:
        problem(404, "Письмо не найдено")
    return row


def message_view(row):
    return {key: row[key] for key in PUBLIC_MESSAGE}


def require_current_message(message):
    if message["invalidation_reason"] == "contact_changed":
        problem(409, "Адрес получателя изменился. Подготовьте новое письмо")
    if message["invalidation_reason"]:
        problem(409, "Письмо устарело: данные счёта или компании изменились. Подготовьте новое письмо")


def money_text(amount):
    return f"{amount // 100:,}".replace(",", " ") + f",{amount % 100:02d}"


def smtp_configuration(tenant_id):
    host, sender = os.getenv("SMTP_HOST", ""), os.getenv("SMTP_FROM", "")
    bound_tenant = os.getenv("SMTP_TENANT_ID", "")
    return bool(host and sender and bound_tenant and hmac.compare_digest(tenant_id, bound_tenant))


def settings_view(connection, tenant_id):
    row = connection.execute("SELECT s.*,t.company FROM settings s JOIN tenants t ON t.id=s.tenant_id WHERE s.tenant_id=?", (tenant_id,)).fetchone()
    return {**{key: row[key] for key in ("company", "sender_name", "reply_to", "bank_details", "annual_rate", "cooldown_days")},
            "smtp_configured": smtp_configuration(tenant_id), "llm_configured": llm.configured() and provider_allowed(tenant_id)}


def create_session(connection, user, config, status=200):
    token, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    timestamp = datetime.now(timezone.utc)
    connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (timestamp.isoformat(),))
    connection.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (digest(token), user["id"], csrf, (timestamp + timedelta(days=7)).isoformat(), timestamp.isoformat()))
    from .workflow import membership_role
    public = {key: user[key] for key in ("id", "name", "company", "email")}
    public['role'] = membership_role(connection, user)
    public['email_confirmed'] = email_confirmed(connection, user["id"], user["email"])
    public['confirmation_available'] = recovery_configured() and bool(config.app_url)
    from .demo import until as demo_until
    tenant_id = dict(user).get('tenant_id')
    public['demo_until'] = demo_until(connection, tenant_id) if tenant_id else None
    response = JSONResponse({"user": public, "csrf_token": csrf}, status)
    response.set_cookie(COOKIE_NAME, token, max_age=7 * 86400, httponly=True, secure=config.secure_cookies, samesite="lax", path="/")
    return response


# A viewer only looks, but still signs out, changes their own password and switches organisation.
VIEWER_WRITES = ('/api/auth/logout', '/api/auth/password', '/api/auth/confirm-email/send', '/api/monitoring/client-error')


def get_user(request: Request):
    raw_token = request.cookies.get(COOKIE_NAME, "")
    if not raw_token:
        problem(401, "Войдите в аккаунт")
    with database(request.app.state.config) as connection:
        user = connection.execute("""SELECT u.id,u.tenant_id,u.name,u.email,t.company,s.csrf_token
            FROM sessions s JOIN users u ON u.id=s.user_id JOIN tenants t ON t.id=u.tenant_id
            WHERE s.token_hash=? AND s.expires_at>?""", (digest(raw_token), now())).fetchone()
    if user is None:
        problem(401, "Сессия завершена. Войдите снова")
    user = dict(user)
    from .organizations import active_tenant
    with database(request.app.state.config) as connection:
        chosen = active_tenant(connection, user["id"])
    if chosen:
        user.update(tenant_id=chosen["tenant_id"], company=chosen["company"])
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        csrf = request.headers.get("x-csrf-token", "")
        if not csrf or not hmac.compare_digest(csrf, user["csrf_token"]):
            problem(403, "Проверка безопасности не пройдена. Обновите страницу")
    from .workflow import membership_role
    with database(request.app.state.config) as connection:
        role = membership_role(connection, user)
        from .demo import REFUSAL, refused
        demo_refused = refused(connection, user['tenant_id'], request.method, request.url.path)
    # Set before any refusal below, so refused attempts are journaled too.
    request.state.audit_user = dict(id=user['id'], tenant_id=user['tenant_id'], name=user['name'], email=user['email'])
    path = request.url.path
    if demo_refused:
        problem(403, REFUSAL)
    if (role == 'viewer' and request.method not in ('GET', 'HEAD', 'OPTIONS') and path not in VIEWER_WRITES
            and not (path.startswith('/api/organizations/') and path.endswith('/switch'))):
        problem(403, 'Наблюдатель может только смотреть. Изменения вносят руководитель и бухгалтер')
    if role != 'manager' and request.method not in ('GET', 'HEAD', 'OPTIONS'):
        director_only = (path == '/api/settings' or path == '/api/negotiation/policy'
                         or path.startswith('/api/partner/')
                         or (path.startswith('/api/negotiation/') and path.endswith(('/review', '/execute')))
                         or (path.startswith('/api/legal/') and path.endswith(('/review', '/milestones'))))
        if director_only:
            problem(403, 'Это решение доступно только руководителю')
    return dict(user) | {'role': role}


def prefill_organization(config, tenant_id, inn):
    """Company details from the state register right after sign-up; only empty fields are filled."""
    from . import integration_providers as providers
    settings = providers.binding(tenant_id, 'dadata')
    if not providers.configured(settings, 'dadata'):
        return
    try:
        found = providers.read_party(settings, inn)
    except providers.ProviderUnavailable:
        return
    if not found:
        return
    with database(config, write=True) as connection:
        row = connection.execute("SELECT data_json FROM recovery_organization WHERE tenant_id=?", (tenant_id,)).fetchone()
        current = json.loads(row["data_json"]) if row else {}
        for key in ('full_name', 'ogrn', 'legal_address', 'signatory'):
            if found.get(key) and (not current.get(key) or key == 'full_name'):
                current[key] = found[key]
        connection.execute("UPDATE recovery_organization SET data_json=?,updated_at=? WHERE tenant_id=?", (json.dumps(current, ensure_ascii=False), now(), tenant_id))


def insert_invoice(connection, tenant_id, data):
    return create_invoice(connection, tenant_id, data)


def create_app():
    config = Config.from_environment()

    @asynccontextmanager
    async def lifespan(application):
        initialize(config)
        worker = None
        if os.getenv('WORKFLOW_WORKER_ENABLED', 'true' if config.production else 'false').lower() == 'true':
            from .workflow import scheduler_loop
            worker = asyncio.create_task(scheduler_loop(config))
        try:
            yield
        finally:
            if worker:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker

    application = FastAPI(title="Mandato API", version="1.0.0", lifespan=lifespan,
                          docs_url=None if config.production else "/api/docs", redoc_url=None,
                          openapi_url=None if config.production else "/api/openapi.json")
    application.state.config = config
    application.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)
    application.add_middleware(GuardMiddleware, config=config)

    @application.middleware("http")
    async def journal(request: Request, call_next):
        response = await call_next(request)
        actor = request.scope.get("state", {}).get("audit_user")
        if actor and (request.method in audit.WRITE_METHODS or audit.is_export(request.method, request.url.path)):
            ip = (request.client.host if request.client else "")
            await run_in_threadpool(audit.record_request, config, actor, request.method, request.url.path, response.status_code, ip)
        return response

    @application.exception_handler(Exception)
    async def server_error(request, error):
        """An unexpected failure gets a short code: the client quotes it, we find the trace in the log.
        Neither the error text nor the request body is shown to the client."""
        code = secrets.token_hex(4).upper()
        logging.getLogger("mandato").error("Error %s on %s %s", code, request.method, request.url.path, exc_info=error)
        await run_in_threadpool(monitoring.server_error, config, request, error, code)
        support = os.getenv("SUPPORT_EMAIL", "").strip()
        where = f"Напишите на {support} и укажите код {code}." if support else f"Если повторится, сообщите в поддержку код {code}."
        return JSONResponse({"detail": f"Сбой на сервере. {where}", "code": code}, status_code=500)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        # Never reflect passwords, CSV contents or draft bodies in validation errors.
        details = [{"loc": item["loc"], "msg": russian(item), "type": item["type"]} for item in error.errors()]
        return JSONResponse({"detail": details}, status_code=422)

    @application.get("/api/release")
    def release():
        """Release passport: what exactly runs here. No secrets, no client data."""
        from .agent_graph import PROMPT_VERSION
        from .ai_provider import status as ai_status
        from .database import SCHEMA_VERSION
        tariff = json.loads((Path(__file__).with_name("fee_tariff.json")).read_text(encoding="utf-8"))
        return {"product": "Mandato", "release": os.getenv("MANDATO_RELEASE", "local"), "schema_version": SCHEMA_VERSION,
                "tariff_version": tariff.get("version"), "prompt_version": PROMPT_VERSION, "ai": ai_status(),
                "storage": "postgresql" if config.database_url else "sqlite", "timezone": os.getenv("APP_TIMEZONE", "Europe/Moscow")}

    @application.get("/api/health")
    def health():
        with database(config) as connection:
            connection.execute("SELECT 1")
        return {"status": "ok"}

    @application.post("/api/auth/register", status_code=201)
    def register(data: Register, tasks: BackgroundTasks):
        import sqlite3
        password_hash = PASSWORDS.hash(data.password)
        try:
            with database(config, write=True) as connection:
                tenant_id, user_id = identifier(), identifier()
                connection.execute("INSERT INTO tenants VALUES(?,?,?)", (tenant_id, data.company, now()))
                connection.execute("INSERT INTO users VALUES(?,?,?,?,?,?)", (user_id, tenant_id, data.name, data.email, password_hash, now()))
                connection.execute("INSERT INTO workflow_memberships VALUES(?,?,?,?)", (user_id, tenant_id, "manager", now()))
                connection.execute("INSERT INTO settings(tenant_id,sender_name,reply_to) VALUES(?,?,?)", (tenant_id, data.name, data.email))
                if data.terms_accepted is True:
                    # Registration acceptance is append-only and shares the
                    # identity/session transaction. Legacy clients imply none.
                    connection.execute("INSERT INTO registration_acceptances(user_id,tenant_id,terms_version,accepted_at) VALUES(?,?,?,?)", (user_id, tenant_id, data.terms_version, now()))
                if data.personal_data_consent is True:
                    connection.execute("INSERT INTO personal_data_consents(user_id,tenant_id,document_version,accepted_at) VALUES(?,?,?,?)", (user_id, tenant_id, data.consent_version, now()))
                if data.inn:
                    connection.execute("INSERT INTO recovery_organization VALUES(?,?,?)", (tenant_id, json.dumps(dict(full_name=data.company, inn=data.inn), ensure_ascii=False), now()))
                    tasks.add_task(prefill_organization, config, tenant_id, data.inn)
                user = {"id": user_id, "name": data.name, "company": data.company, "email": data.email, "tenant_id": tenant_id}
                tasks.add_task(queue_confirmation, config, user_id)
                if confirmation_required():
                    # Owner 29.11: the workspace opens only after the address is confirmed.
                    return JSONResponse({"confirmation_required": True, "email": data.email}, 201)
                return create_session(connection, user, config, 201)
        except sqlite3.IntegrityError:
            problem(409, "Аккаунт с таким email уже существует")

    @application.post("/api/auth/login")
    def login(data: Login, request: Request):
        ip = request.client.host if request.client else ""
        with database(config, write=True) as connection:
            user = connection.execute("SELECT u.*,t.company FROM users u JOIN tenants t ON t.id=u.tenant_id WHERE u.email=?", (data.email,)).fetchone()
            try:
                valid = PASSWORDS.verify(user["password_hash"] if user else DUMMY_HASH, data.password)
            except VerificationError:
                valid = False
            if not valid or not user:
                # Recorded and committed before the refusal, which would roll it back.
                if user:
                    audit.write(connection, user["tenant_id"], user["id"], audit.actor_text(user), "Неудачная попытка входа", "", False, ip)
                refused = True
            else:
                refused = False
        if refused:
            problem(401, "Неверный email или пароль")
        if confirmation_required():
            with database(config) as connection:
                confirmed = email_confirmed(connection, user["id"], user["email"])
            if not confirmed:
                if not queue_confirmation(config, user["id"]):
                    problem(503, "Не удалось отправить письмо для подтверждения. Попробуйте войти ещё раз через минуту.")
                problem(403, "Подтвердите почту. Проверьте входящие и папку «Спам». Если письма нет, попробуйте войти ещё раз через минуту.")
        with database(config, write=True) as connection:
            user = connection.execute("SELECT u.*,t.company FROM users u JOIN tenants t ON t.id=u.tenant_id WHERE u.id=?", (user["id"],)).fetchone()
            from .organizations import active_tenant
            chosen = active_tenant(connection, user["id"])
            audit.write(connection, chosen["tenant_id"] if chosen else user["tenant_id"], user["id"], audit.actor_text(user), "Вход", "", True, ip)
            if PASSWORDS.check_needs_rehash(user["password_hash"]):
                connection.execute("UPDATE users SET password_hash=? WHERE id=?", (PASSWORDS.hash(data.password), user["id"]))
            old_token = request.cookies.get(COOKIE_NAME)
            if old_token:
                connection.execute("DELETE FROM sessions WHERE token_hash=?", (digest(old_token),))
            return create_session(connection, user, config)

    @application.get("/api/auth/session")
    def optional_session(request: Request):
        try:
            user = get_user(request)
        except HTTPException as error:
            if error.status_code == 401:
                return {"session": None}
            raise
        return {"session": {"user": public_user(user), "csrf_token": user["csrf_token"]}}

    @application.get("/api/auth/me")
    def me(user=Depends(get_user)):
        return {"user": public_user(user), "csrf_token": user["csrf_token"]}

    def confirmation_required():
        """Confirmation is enforced only where service mail can deliver the link."""
        return recovery_configured() and bool(config.app_url)

    def public_user(user):
        from .demo import until as demo_until
        with database(config) as connection:
            confirmed = email_confirmed(connection, user["id"], user["email"])
            demo = demo_until(connection, user["tenant_id"])
        return {key: user[key] for key in ("id", "name", "company", "email", "role")} | {
            "email_confirmed": confirmed, "confirmation_available": recovery_configured() and bool(config.app_url), "demo_until": demo}

    @application.post("/api/auth/logout")
    def logout(request: Request, user=Depends(get_user)):
        with database(config, write=True) as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash=? AND user_id=?", (digest(request.cookies.get(COOKIE_NAME, "")), user["id"]))
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE_NAME, path="/", secure=config.secure_cookies, httponly=True, samesite="lax")
        return response

    @application.get("/api/overview")
    def overview(user=Depends(get_user)):
        with database(config) as connection:
            items = [invoice_view(row) for row in connection.execute("SELECT * FROM invoices WHERE tenant_id=?", (user["tenant_id"],))]
            payments = list(connection.execute("SELECT amount-reversed_amount AS amount,paid_on,bank_payment_id FROM payments WHERE tenant_id=?", (user["tenant_id"],)))
        labels = ["В срок", "1–7 дней", "8–30 дней", "31–60 дней", "61–90 дней", "90+ дней"]
        amounts = [0] * len(labels)
        for item in items:
            days = item["days_overdue"]
            index = 0 if not days else 1 if days <= 7 else 2 if days <= 30 else 3 if days <= 60 else 4 if days <= 90 else 5
            amounts[index] += item["balance"]
        start = business_today() - timedelta(days=6)
        totals = defaultdict(int)
        for payment in payments:
            totals[payment["paid_on"]] += payment["amount"]
        return {
            "total_outstanding": sum(item["balance"] for item in items),
            "overdue_amount": sum(item["balance"] for item in items if item["days_overdue"]),
            "collected_amount": sum(payment["amount"] for payment in payments),
            "bank_confirmed_amount": sum(p["amount"] for p in payments if p["bank_payment_id"]),
            "manual_paid_amount": sum(p["amount"] for p in payments if not p["bank_payment_id"]),
            "historical_paid_amount": sum(i["opening_paid_amount"] for i in items),
            "promised_amount": sum(item["promised_amount"] for item in items if item["status"] == "promised"),
            "invoice_count": len(items), "overdue_count": sum(1 for item in items if item["days_overdue"]),
            "aging": [{"label": label, "amount": amount} for label, amount in zip(labels, amounts)],
            "weekly": [{"date": str(start + timedelta(days=offset)), "amount": totals[str(start + timedelta(days=offset))]} for offset in range(7)],
        }

    @application.get("/api/invoices")
    def list_invoices(search: str = "", status: str = "", priority: str = "", user=Depends(get_user)):
        if len(search) > 200 or status not in ("", "open", "promised", "disputed", "paused", "paid") or priority not in ("", "high", "medium", "low"):
            problem(422, "Некорректный фильтр")
        with database(config) as connection:
            items = [invoice_view(row) for row in connection.execute("SELECT * FROM invoices WHERE tenant_id=? ORDER BY due_on,created_at", (user["tenant_id"],))]
        needle = search.casefold().strip()
        return {"items": [item for item in items if (not needle or needle in " ".join((item["company"], item["inn"], item["number"], item["email"])).casefold()) and (not status or item["status"] == status) and (not priority or item["priority"] == priority)]}

    @application.post("/api/invoices", status_code=201)
    def add_invoice(data: InvoiceInput, user=Depends(get_user)):
        import sqlite3
        try:
            with database(config, write=True) as connection:
                return invoice_view(insert_invoice(connection, user["tenant_id"], data.model_dump(mode="json")))
        except sqlite3.IntegrityError:
            problem(409, "Счёт с таким номером у этого контрагента уже существует")

    @application.post("/api/invoices/import/preview")
    def preview_import(data: RegisterInput, user=Depends(get_user)):
        with database(config) as connection:
            parsed = parse_register(connection, user["tenant_id"], data)
            changes = preview_changes(connection, user["tenant_id"], parsed["items"]) if not parsed["errors"] else []
        parsed.pop("signature")
        parsed["writ_count"] = sum(1 for item in parsed.pop("writs") if item)
        return parsed | {"duplicate_count": sum(c["action"] != "create" for c in changes), "changes": changes}

    @application.post("/api/invoices/import")
    def commit_import(data: RegisterInput, user=Depends(get_user)):
        imported = skipped = 0
        with database(config, write=True) as connection:
            parsed = parse_register(connection, user["tenant_id"], data)
            if parsed["errors"]:
                problem(422, {"message": "Исправьте ошибки: ни один счёт не импортирован", "errors": parsed["errors"]})
            if parsed["mapping_required"]:
                problem(422, "Проверьте, какие столбцы загружать, и подтвердите сопоставление")
            items = parsed["items"]
            changes = preview_changes(connection, user["tenant_id"], items)
            if any(change["action"] in ("update", "conflict") for change in changes):
                problem(409, "Источник содержит изменения или конфликты. Выполните сверку и явно согласуйте изменения")
            writs = []
            for change, writ in zip(changes, parsed["writs"]):
                if change["action"] == "skip": skipped += 1
                else:
                    row = insert_invoice(connection, user["tenant_id"], change["after"])
                    imported += 1
                    if writ:
                        writs.append((row, writ))
            from .recovery import apply_imported_writs
            writ_result = apply_imported_writs(connection, user, writs)
            if data.mapping is not None:
                save_profile(connection, user["tenant_id"], parsed, user["id"], now())
        return {"imported": imported, "skipped": skipped} | (writ_result if writs else {})

    @application.get("/api/invoices/{invoice_id}")
    def invoice_detail(invoice_id: str, user=Depends(get_user)):
        with database(config) as connection:
            invoice = invoice_view(invoice_row(connection, user["tenant_id"], invoice_id))
            events = [{key: row[key] for key in ("id", "type", "title", "detail", "created_at")} for row in connection.execute("SELECT * FROM events WHERE invoice_id=? AND tenant_id=? ORDER BY created_at DESC", (invoice_id, user["tenant_id"]))]
            messages = [message_view(row) for row in connection.execute("SELECT * FROM messages WHERE invoice_id=? AND tenant_id=? ORDER BY created_at DESC", (invoice_id, user["tenant_id"]))]
            payments = [{key: public[key] for key in ("id", "amount", "paid_on", "reference", "created_at", "bank_payment_id", "reversed_amount", "display_reference")} for row in connection.execute("SELECT * FROM payments WHERE invoice_id=? AND tenant_id=? ORDER BY paid_on DESC,created_at DESC", (invoice_id, user["tenant_id"])) for public in [finance.payment_view(connection, row)]]
        return {"invoice": invoice, "events": events, "messages": messages, "payments": payments}

    @application.patch("/api/invoices/{invoice_id}/contact")
    def update_contact(invoice_id: str, data: ContactInput, user=Depends(get_user)):
        with database(config, write=True) as connection:
            row = invoice_row(connection, user["tenant_id"], invoice_id)
            connection.execute("UPDATE invoices SET email=?,notes=? WHERE id=? AND tenant_id=?", (data.email, data.notes, invoice_id, user["tenant_id"]))
            # Old drafts keep their actual recipient and financial snapshot. They
            # must never silently become approved mail to a corrected address.
            connection.execute("UPDATE messages SET status='draft' WHERE invoice_id=? AND tenant_id=? AND status!='sent'", (invoice_id, user["tenant_id"]))
            finance.bump(connection, user["tenant_id"], invoice_id, "contact_changed")
            previous = row["email"] or "не указан"
            current = data.email or "не указан"
            detail = f"Email: {previous} → {current}"
            if data.notes:
                detail += "\n" + data.notes
            event(connection, user["tenant_id"], invoice_id, "contact_updated", "Контакт обновлён", detail)
            return invoice_view(invoice_row(connection, user["tenant_id"], invoice_id))

    @application.post("/api/invoices/{invoice_id}/draft", status_code=201)
    def draft(invoice_id: str, data: DraftInput, user=Depends(get_user)):
        with database(config) as connection:
            contactable(invoice_row(connection, user["tenant_id"], invoice_id))
        wording, source = llm.phrases(data.tone) if provider_allowed(user["tenant_id"], production=config.production) else (llm.fallback(data.tone), "template")
        with database(config, write=True) as connection:
            row = invoice_row(connection, user["tenant_id"], invoice_id)
            contactable(row)
            settings = settings_view(connection, user["tenant_id"])
            balance = finance.balance(row)
            date_text = date.fromisoformat(row["due_on"]).strftime("%d.%m.%Y")
            facts = f"По счёту № {row['number']} от {date.fromisoformat(row['issued_on']).strftime('%d.%m.%Y')} остаётся к оплате {money_text(balance)} ₽. Срок оплаты — {date_text}."
            body = wording["greeting"] + "\n\n" + facts + "\n\n" + wording["request"]
            if settings["bank_details"]:
                body += "\n\nРеквизиты для оплаты:\n" + settings["bank_details"]
            body += "\n\n" + wording["closing"] + "\n" + (settings["sender_name"] or user["name"]) + "\n" + settings["company"]
            message_id = identifier()
            connection.execute("""INSERT INTO messages(id,tenant_id,invoice_id,subject,body,recipient,source,balance_snapshot,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""", (message_id, user["tenant_id"], invoice_id, f"Оплата счёта № {row['number']}", body, row["email"], source, balance, now()))
            event(connection, user["tenant_id"], invoice_id, "draft_created", "Подготовлено письмо", "Мягкий тон" if data.tone == "soft" else "Деловой тон")
            return message_view(message_row(connection, user["tenant_id"], message_id))

    @application.patch("/api/messages/{message_id}")
    def edit_message(message_id: str, data: MessageInput, user=Depends(get_user)):
        with database(config, write=True) as connection:
            message = message_row(connection, user["tenant_id"], message_id)
            if message["status"] == "sent":
                problem(409, "Отправленное письмо нельзя изменить")
            require_current_message(message)
            connection.execute("UPDATE messages SET subject=?,body=?,status='draft' WHERE id=? AND tenant_id=?", (data.subject, data.body, message_id, user["tenant_id"]))
            event(connection, user["tenant_id"], message["invoice_id"], "draft_edited", "Письмо отредактировано", "Для отправки требуется повторное согласование")
            return message_view(message_row(connection, user["tenant_id"], message_id))

    @application.post("/api/messages/{message_id}/approve")
    def approve(message_id: str, user=Depends(get_user)):
        with database(config, write=True) as connection:
            message = message_row(connection, user["tenant_id"], message_id)
            require_current_message(message)
            row = invoice_row(connection, user["tenant_id"], message["invoice_id"])
            contactable(row)
            if message["recipient"] != row["email"]:
                problem(409, "Адрес получателя изменился. Подготовьте новое письмо")
            if message["status"] == "sent":
                problem(409, "Письмо уже отправлено")
            if finance.balance(row) != message["balance_snapshot"]:
                problem(409, "Остаток изменился. Подготовьте новое письмо")
            connection.execute("UPDATE messages SET status='approved' WHERE id=? AND tenant_id=?", (message_id, user["tenant_id"]))
            event(connection, user["tenant_id"], message["invoice_id"], "message_approved", "Письмо согласовано", user["name"])
            return message_view(message_row(connection, user["tenant_id"], message_id))

    @application.post("/api/messages/{message_id}/send")
    def send_message(message_id: str, user=Depends(get_user)):
        failed = False
        with database(config, write=True) as connection:
            message = message_row(connection, user["tenant_id"], message_id)
            require_current_message(message)
            row = invoice_row(connection, user["tenant_id"], message["invoice_id"])
            contactable(row)
            if message["recipient"] != row["email"]:
                problem(409, "Адрес получателя изменился. Подготовьте новое письмо")
            if message["status"] != "approved":
                problem(409, "Перед отправкой согласуйте письмо")
            if finance.balance(row) != message["balance_snapshot"]:
                problem(409, "Остаток изменился. Подготовьте новое письмо")
            if not smtp_configuration(user["tenant_id"]):
                problem(409, "Почта компании не подключена. Письмо сохранено, но не отправлено")
            settings = settings_view(connection, user["tenant_id"])
            from .workflow import current_policy, contact_blocked
            cooldown = max(settings['cooldown_days'], current_policy(connection, user['tenant_id'])['cooldown_days'])
            if contact_blocked(connection, user['tenant_id'], row['counterparty_id'], message['recipient'], cooldown):
                problem(409, 'Выдержите интервал между письмами, заданный в настройках; проверьте неподтверждённые отправки')
            mail = EmailMessage()
            mail["Subject"], mail["To"] = message["subject"], message["recipient"]
            mail["From"] = formataddr((settings["sender_name"] or user["name"], os.environ["SMTP_FROM"]))
            if settings["reply_to"]:
                mail["Reply-To"] = settings["reply_to"]
            mail["Message-ID"] = f"<{message_id}@{os.environ['SMTP_FROM'].split('@')[-1]}>"
            mail.set_content(message["body"])
            accepted = False
            try:
                port = int(os.getenv("SMTP_PORT", "587"))
                use_ssl = os.getenv("SMTP_USE_SSL", "false").lower() == "true"
                smtp_class = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
                arguments = {"timeout": 12}
                if use_ssl:
                    arguments["context"] = ssl.create_default_context()
                with smtp_class(os.environ["SMTP_HOST"], port, **arguments) as smtp:
                    if not use_ssl and os.getenv("SMTP_USE_TLS", "true").lower() == "true":
                        smtp.starttls(context=ssl.create_default_context())
                    if os.getenv("SMTP_USER"):
                        smtp.login(os.environ["SMTP_USER"], os.getenv("SMTP_PASSWORD", ""))
                    if smtp.send_message(mail):
                        raise smtplib.SMTPException("Recipient rejected")
                    accepted = True
            except (OSError, smtplib.SMTPException, ValueError):
                # A positive DATA acknowledgement is definitive even if QUIT
                # subsequently fails. Without that acknowledgement the outcome
                # remains uncertain and a human must reconcile before retrying.
                if not accepted:
                    connection.execute("UPDATE messages SET status='failed',invalidation_reason='smtp_outcome_unknown' WHERE id=? AND tenant_id=?", (message_id, user["tenant_id"]))
                    from .workflow import _exception, case_items
                    case = next(item for item in case_items(connection, user['tenant_id']) if row['id'] in item['invoice_ids'])
                    _exception(connection, user['tenant_id'], case['id'], row['id'], 'delivery_unknown', 'Проверьте журнал почтового сервера: исход отправки не подтверждён.', 'legacy-delivery:' + message_id)
                    event(connection, user["tenant_id"], row["id"], "message_failed", "Отправка не подтверждена", "Проверьте почтовый сервер перед повторным согласованием")
                    failed = True
            if accepted:
                connection.execute("UPDATE messages SET status='sent',sent_at=? WHERE id=? AND tenant_id=?", (now(), message_id, user["tenant_id"]))
                event(connection, user["tenant_id"], row["id"], "message_sent", "Письмо принято почтовым сервером", message["recipient"])
            result = message_view(message_row(connection, user["tenant_id"], message_id))
        if failed:
            problem(502, "Почтовый сервер не подтвердил отправку. Обратитесь к администратору")
        return result

    @application.post("/api/invoices/{invoice_id}/payments")
    def record_payment(invoice_id: str, data: PaymentInput, user=Depends(get_user)):
        with database(config, write=True) as connection:
            return finance.record_manual_payment(connection, user["tenant_id"], invoice_id, data.amount, data.paid_on, data.reference, user["id"])

    @application.post("/api/invoices/{invoice_id}/promise")
    def promise(invoice_id: str, data: PromiseInput, user=Depends(get_user)):
        with database(config, write=True) as connection:
            row = invoice_row(connection, user["tenant_id"], invoice_id)
            finance.record_promise(connection, user["tenant_id"], invoice_id, finance.balance(row), data.date, user["id"], identifier())
            return invoice_view(invoice_row(connection, user["tenant_id"], invoice_id))

    @application.post("/api/invoices/{invoice_id}/status")
    def update_status(invoice_id: str, data: StatusInput, user=Depends(get_user)):
        with database(config, write=True) as connection:
            row = invoice_row(connection, user["tenant_id"], invoice_id)
            if finance.balance(row) <= 0:
                problem(409, "Оплаченный счёт нельзя вернуть в работу")
            connection.execute("UPDATE invoices SET status=?,notes=COALESCE(?,notes) WHERE id=? AND tenant_id=?", (data.status, data.notes, invoice_id, user["tenant_id"]))
            if data.status in ("disputed", "paused"):
                connection.execute("UPDATE messages SET status='draft' WHERE invoice_id=? AND tenant_id=? AND status='approved'", (invoice_id, user["tenant_id"]))
            finance.bump(connection, user["tenant_id"], invoice_id, "status_changed")
            titles = {"open": "Счёт возвращён в работу", "disputed": "Открыт спор по счёту", "paused": "Контакт приостановлен"}
            event(connection, user["tenant_id"], invoice_id, "status_changed", titles[data.status], data.notes or "")
            return invoice_view(invoice_row(connection, user["tenant_id"], invoice_id))

    @application.get("/api/settings")
    def get_settings(user=Depends(get_user)):
        with database(config) as connection:
            return settings_view(connection, user["tenant_id"])

    @application.patch("/api/settings")
    def patch_settings(data: SettingsInput, user=Depends(get_user)):
        values = data.model_dump(exclude_none=True)
        with database(config, write=True) as connection:
            previous = settings_view(connection, user["tenant_id"])
            changed_identity = any(key in values and values[key] != previous[key] for key in ("company", "sender_name", "reply_to", "bank_details"))
            company = values.pop("company", None)
            if company is not None:
                connection.execute("UPDATE tenants SET company=? WHERE id=?", (company, user["tenant_id"]))
            # Keys originate only from the strict Pydantic settings model.
            if values:
                columns = ",".join(key + "=?" for key in values)
                connection.execute(f"UPDATE settings SET {columns} WHERE tenant_id=?", (*values.values(), user["tenant_id"]))
            if changed_identity:
                connection.execute("UPDATE invoices SET revision=revision+1 WHERE tenant_id=?", (user["tenant_id"],))
                affected = list(connection.execute("SELECT DISTINCT invoice_id FROM messages WHERE tenant_id=? AND status!='sent' AND invalidation_reason IS NULL", (user["tenant_id"],)))
                connection.execute("UPDATE messages SET status='draft',invalidation_reason=COALESCE(invalidation_reason,'sender_settings_changed') WHERE tenant_id=? AND status!='sent'", (user["tenant_id"],))
                for row in affected:
                    event(connection, user["tenant_id"], row["invoice_id"], "message_invalidated", "Письмо требует обновления", "Изменены реквизиты или данные отправителя. Подготовьте новое письмо")
            return settings_view(connection, user["tenant_id"])

    @application.get("/api/export")
    def export(user=Depends(get_user)):
        with database(config) as connection:
            items = [invoice_view(row) for row in connection.execute("SELECT * FROM invoices WHERE tenant_id=? ORDER BY due_on", (user["tenant_id"],))]

        def safe(value):
            text = str(value)
            return "'" + text if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r", "\n")) else text

        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(["контрагент", "инн", "email", "номер", "дата", "срок", "сумма", "оплачено", "остаток", "статус"])
        for item in items:
            writer.writerow([safe(item[key]) for key in ("company", "inn", "email", "number", "issued_on", "due_on")] + [money_text(item[key]) for key in ("amount", "paid_amount", "balance")] + [item["status"]])
        return Response("\ufeff" + buffer.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="mandato-invoices.csv"'})

    ctx = SimpleNamespace(config=config, get_user=get_user, database=database, event=event,
                          invoice_row=invoice_row, invoice_view=invoice_view, identifier=identifier,
                          now=now, problem=problem, settings_view=settings_view, contactable=contactable)
    application.include_router(finance.create_router(ctx))
    for module_name in ("legal", "agent", "accounting_import", "portfolio", "integrations", "forecasting", "negotiation", "partner", "workflow", "yandex_services", "account_help", "commercial", "recovery", "financing", "organizations", "audit", "org_documents", "demo", "monitoring"):
        try:
            module = importlib.import_module("server." + module_name)
        except ModuleNotFoundError as error:
            if error.name != "server." + module_name: raise
            continue
        if hasattr(module, "create_router"):
            application.include_router(module.create_router(ctx))

    @application.api_route("/api/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"])
    def missing_api(path: str):
        problem(404, "Метод API не найден")

    web_dist = Path(__file__).resolve().parents[1] / "web" / "dist"
    if (web_dist / "assets").is_dir():
        application.mount("/assets", ImmutableStatic(directory=web_dist / "assets"), name="assets")

    @application.get("/{path:path}")
    def frontend(path: str):
        candidate = (web_dist / path).resolve()
        if candidate.is_relative_to(web_dist.resolve()) and candidate.is_file():
            return FileResponse(candidate)
        if (web_dist / "index.html").is_file():
            public_pages = {"", "product", "solutions", "integrations", "pricing", "security", "demo", "start", "account", "privacy", "terms", "refunds", "cookies", "company", "data-request", "consent"}
            prerendered = web_dist / "_pages" / path.strip("/") / "index.html"
            if path.strip("/") in public_pages and prerendered.is_file():
                return FileResponse(prerendered, headers={"Cache-Control": "no-cache"})
            status = 200 if path.strip("/") in public_pages or path.startswith("app") else 404
            return FileResponse(web_dist / "index.html", status_code=status, headers={"Cache-Control": "no-cache"})
        return JSONResponse({"detail": "Соберите фронтенд: cd web && npm run build"}, 404)

    return application


app = create_app()
