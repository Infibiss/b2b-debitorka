"""Documents of the creditor organisation that go into every court package.

A power of attorney with its validity, the appointment of the director, an
extract from the state register (ЕГРЮЛ/ЕГРИП) and the charter are uploaded
once. Court packages pick the current ones automatically; an expired power of
attorney does not count as present.
"""
import base64
import binascii
import hashlib
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import Field, field_validator

from .business_time import business_today
from .models import Input, single_line

KINDS = {
    'poa': 'Доверенность представителя',
    'appointment': 'Приказ или решение о назначении руководителя',
    'egrul': 'Выписка из ЕГРЮЛ или ЕГРИП',
    'charter': 'Устав',
    'other': 'Другой документ организации',
}
MAX_FILE = 5_000_000
# base64 of a 5 MB scan plus JSON
BODY_BYTES = 7_000_000
UPLOAD_PATH = '/api/organizations/documents'
EGRUL_FRESH_DAYS = 30
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS organization_documents (
 id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL REFERENCES tenants(id),kind TEXT NOT NULL,title TEXT NOT NULL,
 number TEXT NOT NULL DEFAULT '',issued_on TEXT,valid_until TEXT,filename TEXT NOT NULL,content_base64 TEXT NOT NULL,
 sha256 TEXT NOT NULL,size INTEGER NOT NULL,actor_id TEXT NOT NULL,created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS organization_documents_tenant ON organization_documents(tenant_id,kind,created_at)
"""
SIGNATURES = (('.pdf', b'%PDF-'), ('.png', b'\x89PNG\r\n\x1a\n'), ('.jpg', b'\xff\xd8\xff'), ('.jpeg', b'\xff\xd8\xff'))


class DocumentInput(Input):
    kind: Literal['poa', 'appointment', 'egrul', 'charter', 'other']
    title: str = Field(default='', max_length=200)
    number: str = Field(default='', max_length=100)
    issued_on: date | None = None
    valid_until: date | None = None
    filename: str = Field(min_length=1, max_length=150)
    content_base64: str = Field(min_length=8, max_length=BODY_BYTES)

    @field_validator('title', 'number', 'filename')
    @classmethod
    def one_line(cls, value):
        return single_line(value)


def initialize_schema(connection):
    for statement in SCHEMA_SQL.split(';'):
        if statement.strip():
            connection.execute(statement)


def public(row, today):
    item = {key: row[key] for key in ('id', 'kind', 'title', 'number', 'issued_on', 'valid_until', 'filename', 'size', 'created_at')}
    item['download_url'] = f"/api/organizations/documents/{row['id']}/download"
    item['expired'] = bool(row['valid_until'] and row['valid_until'] < today.isoformat())
    item['stale'] = bool(row['kind'] == 'egrul' and row['issued_on'] and (today - date.fromisoformat(row['issued_on'])).days > EGRUL_FRESH_DAYS)
    return item


def current(connection, tenant_id, today=None):
    """The newest valid document of each kind; expired powers of attorney are skipped."""
    today = today or business_today()
    chosen = {}
    for row in connection.execute('SELECT * FROM organization_documents WHERE tenant_id=? ORDER BY created_at DESC,id', (tenant_id,)):
        if row['kind'] == 'other' or row['kind'] in chosen:
            continue
        if row['valid_until'] and row['valid_until'] < today.isoformat():
            continue
        chosen[row['kind']] = dict(row)
    return chosen


def has_valid_poa(connection, tenant_id, today=None):
    return 'poa' in current(connection, tenant_id, today)


def file_content(row):
    content = base64.b64decode(row['content_base64'])
    if hashlib.sha256(content).hexdigest() != row['sha256']:
        raise ValueError('checksum')
    return content


def create_router(ctx):
    router = APIRouter(prefix='/api/organizations/documents', tags=['organization documents'])

    @router.get('')
    def documents(user=Depends(ctx.get_user)):
        today = business_today()
        with ctx.database(ctx.config) as c:
            rows = c.execute('SELECT * FROM organization_documents WHERE tenant_id=? ORDER BY created_at DESC,id', (user['tenant_id'],)).fetchall()
            chosen = {item['id'] for item in current(c, user['tenant_id'], today).values()}
        return dict(items=[public(row, today) | {'in_packages': row['id'] in chosen} for row in rows], kinds=KINDS)

    @router.post('', status_code=201)
    def upload(data: DocumentInput, user=Depends(ctx.get_user)):
        if user['role'] != 'manager':
            ctx.problem(403, 'Документы организации добавляет руководитель')
        try:
            content = base64.b64decode(data.content_base64, validate=True)
        except (ValueError, binascii.Error):
            ctx.problem(422, 'Не удалось прочитать файл')
        if len(content) > MAX_FILE:
            ctx.problem(422, 'Файл должен быть не больше 5 МБ')
        name = data.filename.casefold()
        if any(part in data.filename for part in ('/', '\\', '..')) or not any(name.endswith(ext) and content.startswith(magic) for ext, magic in SIGNATURES):
            ctx.problem(422, 'Допустимы PDF, PNG и JPEG с соответствующим содержимым')
        if data.kind == 'poa' and not data.valid_until:
            ctx.problem(422, 'Укажите, до какого числа действует доверенность')
        if data.valid_until and data.issued_on and data.valid_until < data.issued_on:
            ctx.problem(422, 'Срок действия раньше даты выдачи')
        key = ctx.identifier()
        with ctx.database(ctx.config, write=True) as c:
            c.execute('INSERT INTO organization_documents VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      (key, user['tenant_id'], data.kind, data.title or KINDS[data.kind], data.number,
                       data.issued_on.isoformat() if data.issued_on else None, data.valid_until.isoformat() if data.valid_until else None,
                       data.filename, data.content_base64, hashlib.sha256(content).hexdigest(), len(content), user['id'], ctx.now()))
            row = c.execute('SELECT * FROM organization_documents WHERE id=?', (key,)).fetchone()
            return public(row, business_today())

    @router.get('/{document_id}/download')
    def download(document_id: str, user=Depends(ctx.get_user)):
        with ctx.database(ctx.config) as c:
            row = c.execute('SELECT * FROM organization_documents WHERE id=? AND tenant_id=?', (document_id, user['tenant_id'])).fetchone()
        if not row:
            ctx.problem(404, 'Документ не найден')
        try:
            content = file_content(row)
        except ValueError:
            ctx.problem(409, 'Контрольная сумма документа не совпадает')
        return Response(content, media_type='application/octet-stream',
                        headers={'Content-Disposition': f'attachment; filename="mandato-org-{row["kind"]}-{document_id[:8]}{row["filename"][row["filename"].rfind("."):]}"', 'Cache-Control': 'private, no-store'})

    @router.delete('/{document_id}')
    def remove(document_id: str, user=Depends(ctx.get_user)):
        if user['role'] != 'manager':
            ctx.problem(403, 'Документы организации удаляет руководитель')
        with ctx.database(ctx.config, write=True) as c:
            if not c.execute('DELETE FROM organization_documents WHERE id=? AND tenant_id=? RETURNING id', (document_id, user['tenant_id'])).fetchone():
                ctx.problem(404, 'Документ не найден')
        return {'ok': True}

    return router
