"""AttendEase 2.0 community prototype: multi-tenant attendance application.

Local-first demonstration, not a certified academic records system. See docs/SECURITY.md.
"""
from __future__ import annotations

import csv
import asyncio
import base64
import binascii
import html
import httpx
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any
from urllib.parse import quote

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image, ImageOps, UnidentifiedImageError

import qrcode
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
WEB = ROOT / 'web'
DB_PATH = Path(os.environ.get('ATTENDEASE_DB', str(ROOT / 'attendease.sqlite3')))
DATABASE_URL = os.environ.get('DATABASE_URL', '')
AUDIT_ORDER = 'seq' if DATABASE_URL else 'rowid'
SECRET_FILE = ROOT / '.local-secret'
if os.environ.get('ATTENDEASE_SECRET'):
    APP_SECRET = os.environ['ATTENDEASE_SECRET'].encode()
else:
    if not SECRET_FILE.exists():
        SECRET_FILE.write_text(secrets.token_hex(48))
        try:
            SECRET_FILE.chmod(0o600)
        except OSError:
            pass
    APP_SECRET = SECRET_FILE.read_text().strip().encode()
DEMO_SEED = os.environ.get('ATTENDEASE_DEMO_SEED', '0') == '1'
SECURE_COOKIE = os.environ.get('ATTENDEASE_SECURE_COOKIE', '0') == '1'
PUBLIC_DEMO = os.environ.get('ATTENDEASE_PUBLIC_DEMO', '0') == '1'
SIGNUPS_ENABLED = os.environ.get('ATTENDEASE_SIGNUPS_ENABLED', '0') == '1'
SELFIE_RETENTION_HOURS = min(72, max(1, int(os.environ.get('ATTENDEASE_SELFIE_RETENTION_HOURS', '48'))))
SELFIE_CHECKIN_ENABLED = os.environ.get('ATTENDEASE_SELFIE_CHECKIN_ENABLED', '0') == '1'
STUDENT_EMAIL_OTP_REQUIRED = os.environ.get('ATTENDEASE_STUDENT_EMAIL_OTP_REQUIRED', '1') == '1'

QR_ROTATION_SECONDS = 30
PUBLIC_LIMITS: dict[str, list[float]] = {}
BOOTSTRAP_EMAIL = os.environ.get('ATTENDEASE_BOOTSTRAP_EMAIL', '').strip().lower()
BOOTSTRAP_CODE_HASH = os.environ.get('ATTENDEASE_BOOTSTRAP_CODE_SHA256', '').lower()
BOOTSTRAP_FAILURES = []
BOOTSTRAP_EXPIRY = time.time() + 2 * 3600
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '').strip()
EMAIL_FROM = ' '.join(os.environ.get('ATTENDEASE_FROM_EMAIL', '').split())
EMAIL_ENABLED = bool(RESEND_API_KEY and EMAIL_FROM and '@' in EMAIL_FROM)
EMAIL_FAILURES: dict[str, list[float]] = {}
PRODUCTION = os.environ.get('ATTENDEASE_PRODUCTION', '0') == '1'
if PRODUCTION:
    if DEMO_SEED or PUBLIC_DEMO:
        raise RuntimeError('Production must not enable shared demo accounts or public demo mode.')
    if not STUDENT_EMAIL_OTP_REQUIRED:
        raise RuntimeError('Production student check-ins must require assigned-email OTP verification.')
    if not os.environ.get('ATTENDEASE_SECRET') or len(os.environ['ATTENDEASE_SECRET']) < 32:
        raise RuntimeError('Production requires a securely provisioned persistent application secret.')
    if not SECURE_COOKIE:
        raise RuntimeError('Production requires secure HTTPS session cookies.')
    if not DATABASE_URL and (os.environ.get('ATTENDEASE_PERSISTENT_STORAGE_CONFIRMED') != '1' or not str(DB_PATH).startswith('/var/data/')):
        raise RuntimeError('Production startup blocked: configure DATABASE_URL for PostgreSQL or attach a persistent disk at /var/data.')

app = FastAPI(title='AttendEase 2.0', version='1.0.0-rc')
app.mount('/static', StaticFiles(directory=WEB), name='static')


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)


def iso_after(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat(timespec='seconds')


def uid() -> str:
    return uuid.uuid4().hex


def error(message: str, status=400):
    raise HTTPException(status_code=status, detail=message)


def csv_safe(value: Any) -> str:
    # Prevent CSV values from being interpreted as spreadsheet formulas.
    text = str(value if value is not None else '')
    if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n')):
        return "'" + text
    return text


def clean_string(value: Any, field: str, size=120) -> str:
    if not isinstance(value, str) or not (1 <= len(value.strip()) <= size):
        error(f'{field} must be 1–{size} characters')
    return value.strip()


def email_digest(purpose: str, recipient: str, code: str) -> str:
    return hmac.new(APP_SECRET, f'{purpose}:{recipient}:{code}'.encode(), hashlib.sha256).hexdigest()


def email_throttle(ip: str, purpose: str) -> None:
    """Bound per-client issuance in addition to the persistent recipient limit."""
    key = f'{purpose}:{ip}'
    recent = [x for x in EMAIL_FAILURES.get(key, []) if time.time() - x < 3600]
    if len(recent) >= 15:
        error('Please try again later', 429)
    recent.append(time.time())
    EMAIL_FAILURES[key] = recent


class ResendDeliveryError(RuntimeError):
    """Safe diagnostic category; no recipient, message, API key, or raw provider response."""
    def __init__(self, kind: str, http_status: int | None = None, provider_type: str = 'unknown'):
        super().__init__('Email delivery failed')
        self.kind = kind
        self.http_status = http_status
        self.provider_type = provider_type


def branded_email_html(subject: str, message: str) -> str:
    """Accessible, email-client-friendly AttendEase transactional templates."""
    esc = html.escape
    brand = '#142b39'
    safe_message = esc(message).replace('\n', '<br>')
    otp_match = re.search(r'\b(\d{6})\b', message) if ('code' in subject.lower()) else None
    invite_match = re.search(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/join#token=[A-Za-z0-9_-]{30,200}', message)
    if invite_match and 'invited to teach' in subject.lower():
        person = message.split(', you have been invited', 1)[0].strip()
        workspace_match = re.search(r'invited to join (.+?) as a teacher on AttendEase', message)
        workspace = workspace_match.group(1) if workspace_match else 'your workspace'
        detail = (
            '<div style="text-align:center;color:#76919a;font-family:Georgia,serif;font-size:13px;letter-spacing:4px">YOU ARE</div>'
            '<div style="text-align:center;color:#142b39;font-family:Georgia,serif;font-size:42px;letter-spacing:5px;margin:8px 0 25px">INVITED</div>'
            '<div style="text-align:center;font-size:16px;line-height:1.75;color:#344753">'
            'Hello ' + esc(person) + ',<br>You have been invited to teach in<br>'
            '<strong>' + esc(workspace) + '</strong> on AttendEase.</div>'
            '<div style="text-align:center;margin:35px 0"><a href="' + esc(invite_match.group(0), quote=True) +
            '" style="display:inline-block;background:#497762;color:#ffffff;text-decoration:none;border-radius:7px;padding:16px 30px;font-weight:700">Accept teacher invitation</a></div>'
            '<div style="text-align:center;color:#647681;font-size:13px;line-height:1.7">Create your account password using the secure link above.<br>'
            'This invitation expires in <strong>48 hours</strong> and grants access only to the named workspace.</div>'
        )
    elif otp_match:
        code = otp_match.group(1)
        purpose = 'Classroom verification' if 'classroom' in subject.lower() else ('Password reset' if 'password' in subject.lower() else 'Account verification')
        mins = '5' if 'classroom' in subject.lower() else '10'
        detail = (
            '<div style="text-align:center;font-size:56px;margin:9px 0 18px" aria-hidden="true">🔒</div>'
            '<h1 style="font-size:27px;line-height:1.2;text-align:center;color:#102635;margin:12px 0 15px">Your one-time password</h1>'
            '<div style="text-align:center;font-size:15px;line-height:1.7;color:#465965;margin-bottom:29px">'
            + esc(purpose) + ' for AttendEase. Use the code below to continue.</div>'
            '<div style="background:#edf2f1;border-radius:10px;padding:23px 10px;text-align:center;font-family:Arial,sans-serif;'
            'font-size:38px;font-weight:800;letter-spacing:9px;color:#132a39">' + esc(code) + '</div>'
            '<p style="text-align:center;font-size:14px;color:#637480;line-height:1.7;margin-top:26px">'
            'This code expires in <strong>' + mins + ' minutes</strong>.<br>Never share it with anyone.</p>'
        )
    else:
        detail = '<h1 style="text-align:center;color:#142b39;font-size:24px">' + esc(subject) + '</h1><p style="color:#465965;line-height:1.7">' + safe_message + '</p>'
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"></head>'
        '<body style="margin:0;padding:25px 12px;background:#edf2f3;font-family:Arial,Helvetica,sans-serif;color:#142b39">'
        '<div style="max-width:600px;margin:auto;background:white;border:1px solid #e1e8e9">'
        '<div style="background:' + brand + ';padding:28px 20px;text-align:center;color:#ffffff;font-weight:800;font-size:29px">'
        '▦ AttendEase</div>'
        '<div style="padding:52px 38px 48px">' + detail + '</div>'
        '<div style="border-top:1px solid #e5eaed;margin:0 35px;padding:23px 0 32px;text-align:center;'
        'color:#7b8b94;font-size:12px;line-height:1.7">'
        'This is a transactional message from AttendEase.<br>If you did not request it, you may ignore this email.'
        '</div></div></body></html>'
    )


def deliver_email_sync(recipient: str, subject: str, message: str) -> None:
    """Resend HTTPS API using httpx, with safe, structured diagnostics."""
    if not EMAIL_ENABLED:
        error('Email delivery is not configured', 503)
    payload = {
        'text': message,
        'from': EMAIL_FROM,
        'to': [recipient],
        'subject': subject,
        'html': branded_email_html(subject, message),
    }
    try:
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            response = client.post(
                'https://api.resend.com/emails',
                headers={'Authorization': 'Bearer ' + RESEND_API_KEY,
                         'Content-Type': 'application/json',
                         'Accept': 'application/json'},
                json=payload,
            )
    except (httpx.RequestError, TimeoutError):
        logging.warning('resend_send_network_error')
        raise ResendDeliveryError('network_error') from None
    if response.status_code not in (200, 201, 202):
        provider_type = 'unknown'
        try:
            provider = response.json()
            if isinstance(provider, dict):
                candidate = provider.get('name') or provider.get('code')
                if isinstance(candidate, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', candidate):
                    provider_type = candidate
        except (ValueError, TypeError):
            pass
        logging.warning('resend_send_rejected http_status=%s provider_type=%s response_type=%s',
                        response.status_code, provider_type,
                        response.headers.get('content-type', 'unknown').split(';')[0][:35])
        raise ResendDeliveryError('provider_rejected', response.status_code, provider_type)
async def issue_email_code(recipient: str, purpose: str, ip: str) -> None:
    if not EMAIL_ENABLED:
        error('Email delivery is not configured', 503)
    email_throttle(ip, purpose)
    issued = now()
    floor = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec='seconds')
    with db() as c:
        prior = one(c, 'SELECT COUNT(*) n FROM email_challenges WHERE recipient=? AND purpose=? AND created_at>?',
                    (recipient, purpose, floor))
        if prior and prior['n'] >= 3:
            error('Too many codes requested. Try again later.', 429)
        code = f'{secrets.randbelow(1000000):06d}'
        challenge_id = uid()
        c.execute('INSERT INTO email_challenges (id,purpose,recipient,code_hash,expires_at,attempts,used_at,created_at) '
                  'VALUES (?,?,?,?,?,0,NULL,?)',
                  (challenge_id, purpose, recipient, email_digest(purpose, recipient, code),
                   (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(timespec='seconds'), issued))
    subject = 'AttendEase verification code' if purpose == 'owner_activation' else 'Reset your AttendEase password'
    message = f'Your one-time code is {code}. It expires in 10 minutes. Never share it with anyone.'
    try:
        await asyncio.to_thread(deliver_email_sync, recipient, subject, message)
    except Exception:
        with db() as c:
            c.execute('DELETE FROM email_challenges WHERE id=?', (challenge_id,))
        error('Could not send the email. Check the sender configuration.', 503)


def consume_email_code(c, recipient: str, purpose: str, code: str) -> bool:
    if not isinstance(code, str) or not re.fullmatch(r'\d{6}', code):
        return False
    rec = one(c, 'SELECT * FROM email_challenges WHERE recipient=? AND purpose=? ORDER BY created_at DESC LIMIT 1',
              (recipient, purpose))
    if not rec or rec['used_at'] or rec['attempts'] >= 5 or parse_time(rec['expires_at']) <= datetime.now(timezone.utc):
        return False
    c.execute('UPDATE email_challenges SET attempts=attempts+1 WHERE id=?', (rec['id'],))
    if not hmac.compare_digest(email_digest(purpose, recipient, code), rec['code_hash']):
        return False
    c.execute('UPDATE email_challenges SET used_at=? WHERE id=?', (now(), rec['id']))
    return True


def password_hash(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return 'scrypt$' + salt.hex() + '$' + digest.hex()


def check_password(password: str, stored: str) -> bool:
    try:
        _, salt, expected = stored.split('$')
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, bytes.fromhex(expected))
    except (ValueError, TypeError):
        return False


class PostgresCompatibilityConnection:
    """Small adapter for the SQLite-shaped query interface used by the app.

    SQL values always go through bound parameters, not string interpolation.
    SQLite remains available for tests and local development; hosted deployments
    should use PostgreSQL for persistence across free-instance restarts.
    """

    def __init__(self, url):
        import psycopg
        from psycopg.rows import dict_row
        # sslmode=require avoids leaking attendance records over plaintext links.
        self._pg = psycopg.connect(url, connect_timeout=12, autocommit=True,
                                   row_factory=dict_row, sslmode='require')

    def execute(self, query, params=()):
        import psycopg
        sql = query.strip()
        if sql.upper() == 'BEGIN IMMEDIATE':
            sql = 'BEGIN'
        if sql.upper().startswith('INSERT OR IGNORE INTO'):
            sql = re.sub(r'^INSERT\s+OR\s+IGNORE\s+INTO', 'INSERT INTO', sql, flags=re.IGNORECASE)
            sql += ' ON CONFLICT DO NOTHING'
        sql = sql.replace('?', '%s')
        try:
            return self._pg.execute(sql, tuple(params))
        except psycopg.errors.UniqueViolation as exc:
            raise sqlite3.IntegrityError('Record already exists') from exc

    def executescript(self, script):
        for statement in script.split(';'):
            sql = statement.strip()
            if not sql or sql.upper().startswith('PRAGMA'):
                continue
            self.execute(sql)
        self.execute('ALTER TABLE audits ADD COLUMN IF NOT EXISTS seq BIGSERIAL')

    def close(self):
        self._pg.close()


@contextmanager
def db():
    if DATABASE_URL:
        conn = PostgresCompatibilityConnection(DATABASE_URL)
    else:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH), timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys = ON')
        conn.execute('PRAGMA busy_timeout=10000')
    try:
        yield conn
    finally:
        conn.close()


def rows(conn, query, params=()):
    return [dict(r) for r in conn.execute(query, params).fetchall()]


def one(conn, query, params=()):
    r = conn.execute(query, params).fetchone()
    return dict(r) if r else None


def init_db():
    with db() as c:
        c.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
                pw_hash TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS platform_admins (
                user_id TEXT PRIMARY KEY REFERENCES users(id), role TEXT NOT NULL CHECK(role='superadmin'),
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS email_challenges (
                id TEXT PRIMARY KEY, purpose TEXT NOT NULL, recipient TEXT NOT NULL,
                code_hash TEXT NOT NULL, expires_at TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, used_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_email_challenges_recipient
                ON email_challenges(recipient,purpose,created_at);
            CREATE TABLE IF NOT EXISTS login_sessions (
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
                expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS workspaces (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'demo', owner_id TEXT NOT NULL REFERENCES users(id),
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata', grace_hours INTEGER NOT NULL DEFAULT 24,
                reconciliation_hours INTEGER NOT NULL DEFAULT 48, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS memberships (
                workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                user_id TEXT NOT NULL REFERENCES users(id),
                base_role TEXT NOT NULL CHECK(base_role IN ('owner','admin','teacher','student')),
                active INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(workspace_id,user_id)
            );
            CREATE TABLE IF NOT EXISTS teacher_invitations (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                email TEXT NOT NULL, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL, accepted_at TEXT, created_by TEXT NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_teacher_invitations_workspace
                ON teacher_invitations(workspace_id,email,created_at);
            CREATE TABLE IF NOT EXISTS classes (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                title TEXT NOT NULL, code TEXT NOT NULL, teacher_id TEXT REFERENCES users(id),
                created_at TEXT NOT NULL, UNIQUE(workspace_id,code)
            );
            CREATE TABLE IF NOT EXISTS teaching_timetable (
                id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                class_id TEXT NOT NULL REFERENCES classes(id),
                teacher_id TEXT NOT NULL REFERENCES users(id),
                weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
                start_local TEXT NOT NULL, end_local TEXT NOT NULL,
                room TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(class_id,weekday,start_local)
            );
            CREATE INDEX IF NOT EXISTS ix_timetable_teacher_day ON teaching_timetable(workspace_id,teacher_id,weekday,start_local);
            CREATE TABLE IF NOT EXISTS learners (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                name TEXT NOT NULL, student_code TEXT NOT NULL,
                linked_user_id TEXT REFERENCES users(id), created_at TEXT NOT NULL,
                UNIQUE(workspace_id,student_code)
            );
            CREATE TABLE IF NOT EXISTS learner_emails (
                learner_id TEXT PRIMARY KEY REFERENCES learners(id),
                workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                email TEXT NOT NULL, UNIQUE(workspace_id,email)
            );
            CREATE TABLE IF NOT EXISTS enrolments (
                class_id TEXT NOT NULL REFERENCES classes(id), learner_id TEXT NOT NULL REFERENCES learners(id),
                PRIMARY KEY(class_id,learner_id)
            );
            CREATE TABLE IF NOT EXISTS class_sessions (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                class_id TEXT NOT NULL REFERENCES classes(id), title TEXT NOT NULL,
                starts_at TEXT NOT NULL, ends_at TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'scheduled',
                created_by TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS challenges (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES class_sessions(id),
                nonce TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS checkin_tickets (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES class_sessions(id),
                expires_at TEXT NOT NULL, used_at TEXT
            );
            CREATE TABLE IF NOT EXISTS checkin_email_challenges (
                ticket_id TEXT PRIMARY KEY REFERENCES checkin_tickets(id),
                session_id TEXT NOT NULL REFERENCES class_sessions(id),
                learner_id TEXT NOT NULL REFERENCES learners(id),
                recipient TEXT NOT NULL, code_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                verified_at TEXT, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_checkin_email_session ON checkin_email_challenges(session_id,learner_id,created_at);
            CREATE TABLE IF NOT EXISTS selfie_checkins (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES class_sessions(id),
                learner_id TEXT NOT NULL REFERENCES learners(id),
                status TEXT NOT NULL CHECK(status IN ('provisional','flagged','confirmed','rejected')),
                photo_cipher TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                reviewed_by TEXT, reviewed_at TEXT, review_note TEXT,
                UNIQUE(session_id,learner_id)
            );
            CREATE INDEX IF NOT EXISTS ix_selfie_checkins_session ON selfie_checkins(session_id,status);
            CREATE INDEX IF NOT EXISTS ix_selfie_checkins_expiry ON selfie_checkins(expires_at);
            CREATE TABLE IF NOT EXISTS attendance (
                session_id TEXT NOT NULL REFERENCES class_sessions(id),
                learner_id TEXT NOT NULL REFERENCES learners(id),
                status TEXT NOT NULL CHECK(status IN ('present','absent','late','excused','unconfirmed')),
                source TEXT NOT NULL, finalised INTEGER NOT NULL DEFAULT 0,
                decided_by TEXT, updated_at TEXT NOT NULL,
                PRIMARY KEY(session_id,learner_id)
            );
            CREATE TABLE IF NOT EXISTS claims (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES class_sessions(id),
                learner_id TEXT NOT NULL REFERENCES learners(id),
                user_id TEXT NOT NULL REFERENCES users(id),
                qr_hash TEXT NOT NULL, device_at TEXT, received_at TEXT NOT NULL,
                status TEXT NOT NULL, reason TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS appeals (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                session_id TEXT NOT NULL REFERENCES class_sessions(id),
                learner_id TEXT NOT NULL REFERENCES learners(id),
                requested_by TEXT NOT NULL REFERENCES users(id), reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open', decision TEXT, decided_by TEXT, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS custom_roles (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                name TEXT NOT NULL, version INTEGER NOT NULL, permissions TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS role_versions (
                id TEXT PRIMARY KEY, role_id TEXT NOT NULL REFERENCES custom_roles(id),
                version INTEGER NOT NULL, permissions TEXT NOT NULL,
                published_by TEXT NOT NULL REFERENCES users(id), published_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS role_drafts (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                role_id TEXT REFERENCES custom_roles(id), name TEXT NOT NULL,
                permissions TEXT NOT NULL, created_by TEXT NOT NULL REFERENCES users(id),
                status TEXT NOT NULL DEFAULT 'pending', reviewed_by TEXT, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS custom_role_assignments (
                workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                user_id TEXT NOT NULL REFERENCES users(id), role_id TEXT NOT NULL REFERENCES custom_roles(id),
                class_id TEXT NOT NULL DEFAULT '', PRIMARY KEY(workspace_id,user_id,role_id,class_id)
            );
            CREATE TABLE IF NOT EXISTS audits (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                actor_id TEXT REFERENCES users(id), event TEXT NOT NULL, payload TEXT NOT NULL,
                created_at TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_claim_session ON claims(session_id);
            CREATE INDEX IF NOT EXISTS ix_sessions_class ON class_sessions(class_id);
            CREATE INDEX IF NOT EXISTS ix_audits_workspace ON audits(workspace_id,created_at);
        ''')
        if DEMO_SEED and not one(c, 'SELECT id FROM users LIMIT 1'):
            seed(c)


def audit(c, wid: str, actor: str | None, event: str, payload: dict):
    prev = one(c, f'SELECT hash FROM audits WHERE workspace_id=? ORDER BY {AUDIT_ORDER} DESC LIMIT 1', (wid,))
    prev_hash = prev['hash'] if prev else 'genesis'
    aid = uid()
    created = now()
    serialized = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    digest = hmac.new(APP_SECRET, f'{prev_hash}|{aid}|{wid}|{actor}|{event}|{serialized}|{created}'.encode(), hashlib.sha256).hexdigest()
    c.execute('INSERT INTO audits (id,workspace_id,actor_id,event,payload,created_at,prev_hash,hash) VALUES (?,?,?,?,?,?,?,?)', (aid, wid, actor, event, serialized, created, prev_hash, digest))


def seed(c):
    people = [
        ('admin', 'Maya Patel', 'admin@attendease.local'),
        ('governor', 'Rohan Mehta', 'governor@attendease.local'),
        ('teacher', 'Aisha Khan', 'teacher@attendease.local'),
        ('student', 'Aarav Shah', 'student@attendease.local'),
        ('coach', 'Independent Tutor', 'coach@attendease.local')
    ]
    for code, name, email in people:
        c.execute('INSERT INTO users VALUES (?,?,?,?,?)', (code, name, email, password_hash('Demo123!'), now()))
    c.execute('INSERT INTO workspaces VALUES (?,?,?,?,?,?,?,?,?)',
              ('york-demo', 'Northstar University (Demo)', 'university', 'verified', 'admin', 'Asia/Kolkata', 24, 48, now()))
    c.execute('INSERT INTO workspaces VALUES (?,?,?,?,?,?,?,?,?)',
              ('coach-space', 'Independent Tutoring', 'educator', 'personal', 'coach', 'Asia/Kolkata', 24, 48, now()))
    for uid_, role in [('admin','owner'),('governor','admin'),('teacher','teacher'),('student','student')]:
        c.execute('INSERT INTO memberships VALUES (?,?,?,1)', ('york-demo', uid_, role))
    c.execute('INSERT INTO memberships VALUES (?,?,?,1)', ('coach-space','coach','owner'))
    c.execute('INSERT INTO classes VALUES (?,?,?,?,?,?)', ('cs101','york-demo','Introduction to Computer Science','CS101','teacher',now()))
    c.execute('INSERT INTO classes VALUES (?,?,?,?,?,?)', ('coaching101','coach-space','Mathematics Tutoring','MATH01','coach',now()))
    learners = [('learner-aarav','Aarav Shah','STU001','student'), ('learner-riya','Riya Kapoor','STU002',None),
                ('learner-om','Om Verma','STU003',None), ('learner-sana','Sana Ali','STU004',None)]
    for learner_id,name,code,linked in learners:
        c.execute('INSERT INTO learners VALUES (?,?,?,?,?,?)', (learner_id,'york-demo',name,code,linked,now()))
        c.execute('INSERT INTO enrolments VALUES (?,?)', ('cs101',learner_id))
    c.execute('INSERT INTO learners VALUES (?,?,?,?,?,?)', ('learner-tutor','coach-space','Demo Learner','TUT001',None,now()))
    c.execute('INSERT INTO enrolments VALUES (?,?)', ('coaching101','learner-tutor'))
    n = datetime.now(timezone.utc)
    paststart = (n - timedelta(days=2)).isoformat(timespec='seconds')
    pastend = (n - timedelta(days=2,hours=-1)).isoformat(timespec='seconds')
    start = (n - timedelta(minutes=5)).isoformat(timespec='seconds')
    end = (n + timedelta(minutes=55)).isoformat(timespec='seconds')
    for sid, title, start_at, end_at in [('lecture-old','Lecture 01 — Finished',paststart,pastend),
                                         ('lecture-live','Lecture 02 — Today',start,end)]:
        state = 'closed' if sid=='lecture-old' else 'open'
        c.execute('INSERT INTO class_sessions VALUES (?,?,?,?,?,?,?,?,?)',
                  (sid,'york-demo','cs101',title,start_at,end_at,state,'teacher',now()))
        c.execute('INSERT INTO challenges VALUES (?,?,?,?)',(uid(),sid,secrets.token_hex(14),now()))
    for learner,status in [('learner-aarav','present'),('learner-riya','present')]:
        c.execute('INSERT INTO attendance VALUES (?,?,?,?,?,?,?)',
                  ('lecture-old',learner,status,'manual',1,'teacher',now()))
    audit(c,'york-demo','admin','demo.initialized',{'notice':'Synthetic learning data only'})


init_db()

def activate_authorized_single_university_pilot():
    """One-time scoped owner pilot activation; not institutional verification."""
    wid = os.environ.get('ATTENDEASE_PILOT_WORKSPACE_ID', '').strip()
    if not wid:
        return
    with db() as c:
        w=one(c,"""SELECT w.id,w.status,w.kind,w.name,w.owner_id,u.email
                  FROM workspaces w JOIN users u ON u.id=w.owner_id WHERE w.id=?""",(wid,))
        if not w or w['status']!='demo':
            return
        authorised=one(c,"SELECT user_id FROM platform_admins WHERE user_id=? AND role='superadmin'",(w['owner_id'],))
        if not (w['kind']=='university' and w['name']=='University of York Mumbai HCI Classes'
                and w['email'].lower()==BOOTSTRAP_EMAIL and authorised):
            raise RuntimeError('Pilot activation rejected: owner and workspace identity must match')
        c.execute('BEGIN IMMEDIATE')
        try:
            c.execute("UPDATE workspaces SET status='pilot' WHERE id=? AND status='demo'",(wid,))
            audit(c,wid,w['owner_id'],'workspace.pilot_activated',
                  {'mode':'scoped_founder_pilot','institution_independently_verified':False})
            c.execute('COMMIT')
        except Exception:
            c.execute('ROLLBACK')
            raise

activate_authorized_single_university_pilot()

FAILED_LOGINS: dict[str, list[float]] = {}


async def body(req: Request):
    try:
        d = await req.json()
    except Exception:
        error('Expected JSON request body')
    if not isinstance(d, dict):
        error('Expected JSON object')
    return d


@app.middleware('http')
async def simple_csrf(req: Request, call_next):
    if req.url.path.startswith('/api/') and req.method not in ('GET','HEAD','OPTIONS'):
        if req.headers.get('X-AttendEase-Request') != '1':
            return JSONResponse({'detail': 'Missing anti-CSRF request header'},status_code=403)
        origin = req.headers.get('origin')
        if origin:
            expected = f'{req.url.scheme}://{req.headers.get("host", "")}'
            # Reverse proxies should supply trusted forwarded scheme via their ASGI server config.
            if origin != expected:
                return JSONResponse({'detail': 'Invalid request origin'},status_code=403)
    response = await call_next(req)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Permissions-Policy'] = 'camera=(self), microphone=(), geolocation=()'
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
        "media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    )
    if req.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    if SECURE_COOKIE:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    return response


def current_user(req: Request, c):
    token = req.cookies.get('ae_session','')
    if not token:
        return None
    return one(c, '''SELECT u.id, u.name, u.email FROM login_sessions s
                    JOIN users u ON u.id=s.user_id
                    WHERE s.token_hash=? AND s.expires_at>?''', (hashlib.sha256(token.encode()).hexdigest(),now()))


def require_user(req, c):
    user = current_user(req,c)
    if not user:
        error('Please sign in',401)
    if not one(c,"SELECT 1 FROM memberships WHERE user_id=? AND active=1 AND base_role IN ('owner','admin','teacher') LIMIT 1",(user['id'],)):
        error('Student accounts are retired. Scan the classroom QR instead.',403)
    return user


def membership(c, uid_, wid):
    return one(c, 'SELECT * FROM memberships WHERE workspace_id=? AND user_id=? AND active=1',(wid,uid_))


def is_platform_superadmin(c, user_id):
    # Platform authority never creates silent access to a different workspace.
    return bool(one(c, "SELECT user_id FROM platform_admins WHERE user_id=? AND role='superadmin'", (user_id,)))

BASE_PERMISSIONS = {
    'owner': {'*'},
    'admin': {'*'},
    'teacher': {'class.view','session.create','session.manage','roster.view','attendance.manual',
                'attendance.reconcile','attendance.report','learner.view'},
    'student': {'attendance.self','appeals.create'}
}
CUSTOM_PERMISSIONS = {'class.view','session.create','session.manage','roster.view','learner.view',
                      'attendance.manual','attendance.reconcile','attendance.report',
                      'appeals.review','roles.draft','role.assign','roster.manage','class.manage'}
PROTECTED_PERMISSIONS = {'roles.publish','workspace.manage','security.recover','workspace.transfer','audit.delete'}


def has_permission(c, user_id, wid, perm, class_id=None):
    member = membership(c,user_id,wid)
    if not member:
        return False
    # Super Admin can authorise internal actions in workspaces where they are a member.
    if is_platform_superadmin(c, user_id):
        return True
    base = member['base_role']
    if '*' in BASE_PERMISSIONS[base]:
        return True
    if perm in BASE_PERMISSIONS[base]:
        if base == 'teacher' and perm in {'class.view','session.create','session.manage','roster.view',
                 'attendance.manual','attendance.reconcile','attendance.report','learner.view'}:
            return bool(class_id and one(c,'SELECT id FROM classes WHERE id=? AND workspace_id=? AND teacher_id=?',
                                         (class_id,wid,user_id)))
        return True
    assignments = rows(c, '''SELECT a.class_id,r.permissions FROM custom_role_assignments a
                            JOIN custom_roles r ON r.id=a.role_id
                            WHERE a.workspace_id=? AND a.user_id=?''',(wid,user_id))
    for a in assignments:
        if perm not in json.loads(a['permissions']):
            continue
        if a['class_id'] and a['class_id'] != (class_id or ''):
            continue
        return True
    return False


def require_workspace(req,c,wid,perm=None,class_id=None):
    user=require_user(req,c)
    if not membership(c,user['id'],wid):
        error('No access to this workspace',403)
    if perm and not has_permission(c,user['id'],wid,perm,class_id):
        error('Insufficient permission',403)
    return user


def require_class(req,c,wid,cid,permission='class.view'):
    cls=one(c,'SELECT * FROM classes WHERE id=? AND workspace_id=?',(cid,wid))
    if not cls:
        error('Class not found',404)
    user=require_workspace(req,c,wid,permission,cid)
    return user,cls


def require_session(req,c,sid,perm='session.manage'):
    sess=one(c,'SELECT * FROM class_sessions WHERE id=?',(sid,))
    if not sess:
        error('Session not found',404)
    user=require_workspace(req,c,sess['workspace_id'],perm,sess['class_id'])
    if sess['state']=='cancelled':
        error('This attendance session was deleted',410)
    return user,sess


def check_workspace_writable(c,wid):
    ws=one(c,'SELECT * FROM workspaces WHERE id=?',(wid,))
    if not ws:
        error('Workspace not found',404)
    if ws['status']=='demo':
        error('This provisional institution is demo-only; activate an authorised pilot or verify the institution',403)
    if ws['status'] not in ('personal','verified','pilot'):
        error('Workspace is not active',403)
    return ws


def claim_token(session_id,nonce):
    payload=f'AE2:{session_id}:{nonce}'
    sig=hmac.new(APP_SECRET,payload.encode(),hashlib.sha256).hexdigest()
    return f'{payload}:{sig}'


def verify_claim_token(c,token):
    if not isinstance(token,str) or len(token)>512:
        error('Invalid QR token')
    pieces=token.split(':')
    if len(pieces)!=4 or pieces[0]!='AE2':
        error('Invalid QR token')
    _,sid,nonce,sig=pieces
    payload=':'.join(pieces[:3])
    expected=hmac.new(APP_SECRET,payload.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected,sig):
        error('QR token signature invalid',422)
    ch=one(c,'SELECT id FROM challenges WHERE session_id=? AND nonce=?',(sid,nonce))
    if not ch:
        error('QR challenge not recognised',422)
    return sid


@app.get('/api/health')
def health():
    return {'ok':True,'service':'AttendEase 2.0','public_demo':PUBLIC_DEMO,'signups_enabled':SIGNUPS_ENABLED,'selfie_checkin_enabled':SELFIE_CHECKIN_ENABLED,'utc':now()}


@app.get('/api/setup/status')
def setup_status():
    with db() as c:
        return {'required': not bool(one(c, 'SELECT id FROM users LIMIT 1')), 'email_enabled': EMAIL_ENABLED}


@app.post('/api/workspaces/{wid}/admin/test-email')
async def admin_test_resend_email(wid: str, req: Request):
    """Explicit user-triggered connectivity test; only to the authenticated Super Admin."""
    await body(req)
    with db() as c:
        user = require_workspace(req, c, wid)
        if not is_platform_superadmin(c, user['id']):
            error('Only the platform Super Admin can test email delivery', 403)
        recipient = user['email']
    if not EMAIL_ENABLED:
        error('Resend is not configured: add RESEND_API_KEY and ATTENDEASE_FROM_EMAIL in Render', 503)
    email_throttle('admin:' + user['id'], 'resend_diagnostic')
    try:
        await asyncio.to_thread(
            deliver_email_sync, recipient, 'AttendEase Resend connection test',
            'This is a connection test from your AttendEase Super Admin account. No attendance code is included.'
        )
    except ResendDeliveryError as exc:
        hints = {
            401: 'Authentication rejected: check the RESEND_API_KEY value on the Render service.',
            403: 'Resend rejected sending permissions or the sender domain. Verify Sending for theinnovationcircle.online and the key restriction.',
            422: 'Resend rejected a field in the email request. Check ATTENDEASE_FROM_EMAIL and its verified domain.',
            429: 'Resend rate limit reached. Wait before testing again.',
        }
        hint = hints.get(exc.http_status, 'Check Resend API Logs for this request; no email was accepted.')
        if exc.kind == 'network_error':
            hint = 'Render could not reach the Resend API over HTTPS. Inspect Render logs and retry.'
        detail = 'Resend email test failed'
        if exc.http_status is not None:
            detail += ' (HTTP ' + str(exc.http_status) + '; ' + exc.provider_type + ')'
        detail += '. ' + hint
        with db() as c:
            audit(c, wid, user['id'], 'email.connection_test_failed',
                  {'kind': exc.kind, 'http_status': exc.http_status, 'provider_type': exc.provider_type})
        return JSONResponse({'detail': detail, 'status': 'failed',
                             'http_status': exc.http_status, 'provider_type': exc.provider_type},
                            status_code=502)
    except Exception:
        logging.exception('resend_send_unexpected_error_no_email_content_logged')
        with db() as c:
            audit(c, wid, user['id'], 'email.connection_test_failed', {'kind': 'unexpected'})
        error('Resend test failed unexpectedly. Check Render logs for resend_send_unexpected_error.', 502)
    with db() as c:
        audit(c, wid, user['id'], 'email.connection_test_accepted', {'provider': 'resend'})
    return {'ok': True, 'status': 'accepted_by_resend',
            'message': 'Resend accepted the test request. Check the inbox and spam folder for your Super Admin email.'}


@app.post('/api/setup/email-code')
async def initial_owner_email_code(req: Request):
    if not BOOTSTRAP_EMAIL or not BOOTSTRAP_CODE_HASH or DEMO_SEED or PUBLIC_DEMO:
        error('Owner setup is unavailable', 403)
    d = await body(req)
    email = str(d.get('email', '')).strip().lower()
    setup_code = str(d.get('code', '')).strip()
    # Require the out-of-band provisioning secret before sending to avoid a public email-bombing endpoint.
    if email != BOOTSTRAP_EMAIL or not hmac.compare_digest(
        hashlib.sha256(setup_code.encode()).hexdigest(), BOOTSTRAP_CODE_HASH
    ) or time.time() > BOOTSTRAP_EXPIRY:
        error('Invalid activation credentials', 401)
    with db() as c:
        if one(c, 'SELECT id FROM users LIMIT 1'):
            error('Owner setup already completed', 409)
    await issue_email_code(email, 'owner_activation', req.client.host if req.client else 'unknown')
    return {'ok': True, 'message': 'If the email configuration is valid, a verification code was sent.'}


@app.post('/api/setup/activate')
async def activate_first_owner(req: Request):
    # Setup code is provisioned out-of-band in hosting environment.
    # A setup code is not independently verified email ownership.
    if DEMO_SEED or PUBLIC_DEMO or not BOOTSTRAP_EMAIL or not BOOTSTRAP_CODE_HASH:
        error('Owner setup is not configured', 403)
    failures = [at for at in BOOTSTRAP_FAILURES if time.time() - at < 3600]
    BOOTSTRAP_FAILURES[:] = failures
    if len(failures) >= 5 or time.time() > BOOTSTRAP_EXPIRY:
        error('Setup code expired or temporarily locked; rotate the setup code in hosting settings', 429)
    data = await body(req)
    supplied_email = str(data.get('email', '')).strip().lower()
    supplied_code = str(data.get('code', '')).strip()
    password = data.get('password', '')
    email_code = str(data.get('email_code', '')).strip()
    if supplied_email != BOOTSTRAP_EMAIL or len(supplied_code) != 10 or not supplied_code.isdigit() or not hmac.compare_digest(
        hashlib.sha256(supplied_code.encode()).hexdigest(), BOOTSTRAP_CODE_HASH
    ):
        BOOTSTRAP_FAILURES.append(time.time())
        error('Invalid setup credentials', 401)
    if not isinstance(password, str) or len(password) < 14 or len(password) > 256:
        error('Choose a new password between 14 and 256 characters')
    if supplied_code in password:
        error('The one-time code must not be part of your password')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            if one(c, 'SELECT id FROM users LIMIT 1'):
                error('Initial owner is already configured', 409)
            if EMAIL_ENABLED and not consume_email_code(c, supplied_email, 'owner_activation', email_code):
                c.execute('COMMIT')  # persist the failed attempt counter
                error('Invalid or expired email verification code', 401)
            user_id, workspace_id = uid(), uid()
            c.execute('INSERT INTO users VALUES (?,?,?,?,?)',
                      (user_id, 'Armaan Watts', supplied_email, password_hash(password), now()))
            # Initial personal workspace is not a verified academic institution.
            c.execute('INSERT INTO workspaces VALUES (?,?,?,?,?,?,?,?,?)',
                      (workspace_id, 'AttendEase HQ', 'educator', 'personal', user_id,
                       'Asia/Kolkata', 24, 48, now()))
            c.execute('INSERT INTO memberships VALUES (?,?,?,1)', (workspace_id, user_id, 'owner'))
            c.execute('INSERT INTO platform_admins VALUES (?,?,?)', (user_id, 'superadmin', now()))
            audit(c, workspace_id, user_id, 'security.initial_owner_activated',
                  {'owner_email': supplied_email})
            c.execute('COMMIT')
        except Exception:
            try: c.execute('ROLLBACK')
            except Exception: pass
            raise
    return {'ok': True, 'message': 'Initial owner created. Sign in using your new password.'}


@app.post('/api/auth/login')
async def login(req:Request):
    d=await body(req)
    email=clean_string(d.get('email',''),'Email',254).lower()
    password=d.get('password','')
    key=f'{req.client.host if req.client else "unknown"}:{email}'
    failed=[t for t in FAILED_LOGINS.get(key,[]) if time.time()-t<300]
    FAILED_LOGINS[key]=failed
    if len(failed)>=6:
        error('Too many sign-in attempts. Try again later.',429)
    with db() as c:
        user=one(c,'SELECT * FROM users WHERE email=?',(email,))
        if not user or not check_password(password,user['pw_hash']):
            FAILED_LOGINS[key].append(time.time())
            error('Invalid email or password',401)
        if not one(c,"SELECT 1 FROM memberships WHERE user_id=? AND active=1 AND base_role IN ('owner','admin','teacher') LIMIT 1",(user['id'],)):
            error("Student sign-in is disabled; scan the teacher's classroom QR instead",403)
        FAILED_LOGINS.pop(key,None)
        token=secrets.token_urlsafe(40)
        c.execute('INSERT INTO login_sessions VALUES (?,?,?)',
                  (hashlib.sha256(token.encode()).hexdigest(),user['id'],iso_after(12)))
    response=JSONResponse({'ok':True})
    response.set_cookie('ae_session',token,httponly=True,secure=SECURE_COOKIE,samesite='lax',max_age=12*3600,path='/')
    return response


@app.post('/api/auth/password-reset/request')
async def request_password_reset(req: Request):
    if not EMAIL_ENABLED:
        error('Email password recovery is not configured', 503)
    d = await body(req)
    recipient = str(d.get('email', '')).strip().lower()
    if len(recipient) > 254 or '@' not in recipient:
        error('Enter a valid email address')
    with db() as c:
        exists = bool(one(c, 'SELECT id FROM users WHERE email=?', (recipient,)))
    if exists:
        await issue_email_code(recipient, 'password_reset', req.client.host if req.client else 'unknown')
    return {'ok': True, 'message': 'If an account exists, a password reset code will be emailed.'}


@app.post('/api/auth/password-reset/confirm')
async def confirm_password_reset(req: Request):
    if not EMAIL_ENABLED:
        error('Email password recovery is not configured', 503)
    d = await body(req)
    recipient = str(d.get('email', '')).strip().lower()
    code = str(d.get('code', '')).strip()
    password = d.get('password', '')
    if not isinstance(password, str) or not 14 <= len(password) <= 256:
        error('Choose a password of 14–256 characters')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            user = one(c, 'SELECT id FROM users WHERE email=?', (recipient,))
            if not user or not consume_email_code(c, recipient, 'password_reset', code):
                c.execute('COMMIT')  # persist failed attempt counter
                error('Invalid or expired recovery code', 401)
            c.execute('UPDATE users SET pw_hash=? WHERE id=?', (password_hash(password), user['id']))
            c.execute('DELETE FROM login_sessions WHERE user_id=?', (user['id'],))
            c.execute('COMMIT')
        except Exception:
            try: c.execute('ROLLBACK')
            except Exception: pass
            raise
    return {'ok': True, 'message': 'Password changed. Please sign in again.'}


@app.post('/api/auth/logout')
def logout(req:Request):
    token=req.cookies.get('ae_session','')
    if token:
        with db() as c:
            c.execute('DELETE FROM login_sessions WHERE token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),))
    response=JSONResponse({'ok':True})
    response.delete_cookie('ae_session',path='/')
    return response


@app.post('/api/auth/register')
async def register(req:Request):
    if PUBLIC_DEMO or not SIGNUPS_ENABLED:
        error('Public registration is currently closed. Please request an invitation.',403)
    d=await body(req)
    name=clean_string(d.get('name',''),'Name')
    email=clean_string(d.get('email',''),'Email',254).lower()
    pw=d.get('password','')
    if '@' not in email or len(pw)<10:
        error('Use a valid email and a password of at least 10 characters')
    wid=uid(); u=uid()
    with db() as c:
        if one(c,'SELECT id FROM users WHERE email=?',(email,)):
            error('An account with this email already exists',409)
        c.execute('INSERT INTO users VALUES (?,?,?,?,?)',(u,name,email,password_hash(pw),now()))
        c.execute('INSERT INTO workspaces VALUES (?,?,?,?,?,?,?,?,?)',
                  (wid,f'{name}\'s workspace','educator','personal',u,'Asia/Kolkata',24,48,now()))
        c.execute('INSERT INTO memberships VALUES (?,?,?,1)',(wid,u,'owner'))
        audit(c,wid,u,'workspace.created',{'kind':'educator'})
    return {'ok':True,'message':'Personal educator workspace created. Please sign in.'}


@app.get('/api/me')
def me(req:Request):
    with db() as c:
        user=require_user(req,c)
        workspaces=rows(c,'''SELECT w.id,w.name,w.kind,w.status,w.timezone,w.grace_hours,w.reconciliation_hours,
                          m.base_role FROM workspaces w JOIN memberships m ON m.workspace_id=w.id
                          WHERE m.user_id=? AND m.active=1 ORDER BY w.name''',(user['id'],))
        platform_role=one(c, 'SELECT role FROM platform_admins WHERE user_id=?', (user['id'],))
        return {'user':user,'platform_role':platform_role['role'] if platform_role else None,'workspaces':workspaces}


@app.post('/api/workspaces')
async def create_workspace(req:Request):
    if PUBLIC_DEMO:
        error('Creating workspaces is disabled in this shared demo.',403)
    d=await body(req)
    name=clean_string(d.get('name',''),'Workspace name')
    kind=d.get('kind','educator')
    if kind not in ('educator','school','university','coaching'):
        error('Unsupported workspace type')
    with db() as c:
        user=require_user(req,c)
        wid=uid()
        status='personal' if kind=='educator' else 'demo'
        c.execute('INSERT INTO workspaces VALUES (?,?,?,?,?,?,?,?,?)',
                  (wid,name,kind,status,user['id'],'Asia/Kolkata',24,48,now()))
        c.execute('INSERT INTO memberships VALUES (?,?,?,1)',(wid,user['id'],'owner'))
        audit(c,wid,user['id'],'workspace.created',{'kind':kind,'status':status})
    return {'id':wid,'status':status}


@app.get('/api/workspaces/{wid}/overview')
def overview(wid:str,req:Request):
    with db() as c:
        user=require_workspace(req,c,wid)
        ws=one(c,'SELECT * FROM workspaces WHERE id=?',(wid,))
        role=membership(c,user['id'],wid)['base_role']
        if role=='student':
            n=one(c,'SELECT COUNT(*) n FROM learners WHERE workspace_id=? AND linked_user_id=?',(wid,user['id']))['n']
            return {'workspace':ws,'role':role,'stats':{'linked_profiles':n},'recent_sessions':[]}
        if role=='teacher':
            classes=rows(c,'SELECT * FROM classes WHERE workspace_id=? AND teacher_id=?',(wid,user['id']))
        else:
            classes=rows(c,'SELECT * FROM classes WHERE workspace_id=?',(wid,))
        ids=[x['id'] for x in classes]
        recent=[]
        if ids:
            ph=','.join('?' for _ in ids)
            recent=rows(c,f'''SELECT s.*,cl.title class_title FROM class_sessions s JOIN classes cl ON cl.id=s.class_id
                              WHERE s.class_id IN ({ph}) ORDER BY s.starts_at DESC LIMIT 12''',ids)
        total=one(c,'SELECT COUNT(*) n FROM learners WHERE workspace_id=?',(wid,))['n'] if role in ('admin','owner') else 0
        return {'workspace':ws,'role':role,'stats':{'classes':len(classes),'learners':total,'sessions':len(recent)},
                'recent_sessions':recent}


@app.get('/api/workspaces/{wid}/members')
def members(wid:str,req:Request):
    with db() as c:
        require_workspace(req,c,wid,'role.assign')
        return rows(c,'''SELECT u.id,u.name,u.email,m.base_role,m.active
                         FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.workspace_id=? ORDER BY u.name''',(wid,))


@app.get('/api/workspaces/{wid}/teacher-invitations')
def list_teacher_invitations(wid: str, req: Request):
    with db() as c:
        user = require_workspace(req, c, wid)
        if not is_platform_superadmin(c, user['id']):
            error('Only the platform Super Admin can manage teacher invitations', 403)
        return rows(c, """SELECT id,name,email,expires_at,accepted_at,created_at
                         FROM teacher_invitations WHERE workspace_id=?
                         ORDER BY created_at DESC LIMIT 50""", (wid,))


@app.post('/api/workspaces/{wid}/teacher-invitations')
async def invite_workspace_teacher(wid: str, req: Request):
    if PUBLIC_DEMO:
        error('Teacher invitations are not available in public demo mode', 403)
    d = await body(req)
    name = clean_string(d.get('name', ''), 'Teacher name')
    email = clean_string(d.get('email', ''), 'Teacher email', 254).lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        error('Enter a valid teacher email address')
    if not EMAIL_ENABLED:
        error('Email delivery is required to invite a teacher', 503)
    with db() as c:
        user = require_workspace(req, c, wid)
        if not is_platform_superadmin(c, user['id']):
            error('Only the platform Super Admin can invite teachers', 403)
        ws = check_workspace_writable(c, wid)
        member = one(c, """SELECT m.active FROM memberships m JOIN users u ON u.id=m.user_id
                          WHERE m.workspace_id=? AND LOWER(u.email)=?""", (wid,email))
        if member and member['active']:
            error('This email already belongs to an active workspace member', 409)
        recent = one(c, "SELECT COUNT(*) n FROM teacher_invitations WHERE workspace_id=? AND email=? AND created_at>?",
                     (wid,email,(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(timespec='seconds')))
        if recent and recent['n'] >= 3:
            error('Too many invitations for this address. Try again later.', 429)
        invitation_id, token = uid(), secrets.token_urlsafe(32)
        expires_at = (datetime.now(timezone.utc)+timedelta(hours=48)).isoformat(timespec='seconds')
        c.execute('INSERT INTO teacher_invitations VALUES (?,?,?,?,?, ?,NULL,?,?)',
                  (invitation_id,wid,email,name,hashlib.sha256(token.encode()).hexdigest(),
                   expires_at,user['id'],now()))
        audit(c,wid,user['id'],'teacher.invitation_created',{'invitation_id':invitation_id})
    # Fragment tokens never enter HTTP access logs or the Referer header.
    public_url = os.environ.get('ATTENDEASE_PUBLIC_URL','https://attendease-v2-free.onrender.com').rstrip('/')
    link = public_url + '/join#token=' + token
    try:
        await asyncio.to_thread(
            deliver_email_sync, email, 'You are invited to teach on AttendEase',
            f'{name}, you have been invited to join {ws["name"]} as a teacher on AttendEase.\n'
            f'Open this secure invitation link to set up your teacher account: {link}\n'
            'This invitation expires in 48 hours. If you did not expect it, ignore this email.'
        )
    except Exception:
        with db() as c:
            c.execute('DELETE FROM teacher_invitations WHERE id=? AND accepted_at IS NULL',(invitation_id,))
        error('Unable to email the teacher invitation. Check Resend diagnostics in Settings.', 503)
    return {'ok':True,'message':'Invitation email submitted. The teacher can set a password using the emailed link.'}


def get_valid_teacher_invite(c, token: str):
    if not isinstance(token,str) or len(token)>200 or not re.fullmatch(r'[A-Za-z0-9_-]{30,200}', token):
        error('Invalid invitation link', 400)
    invitation=one(c, """SELECT i.*,w.name workspace_name,w.status workspace_status
                         FROM teacher_invitations i JOIN workspaces w ON w.id=i.workspace_id
                         WHERE i.token_hash=?""",(hashlib.sha256(token.encode()).hexdigest(),))
    if not invitation or invitation['accepted_at'] or parse_time(invitation['expires_at'])<=datetime.now(timezone.utc):
        error('This invitation has expired or was already used. Request a new one.', 410)
    if invitation['workspace_status'] not in ('personal','pilot','verified'):
        error('This workspace is not active', 403)
    return invitation


@app.post('/api/public/teacher-invitations/preview')
async def preview_teacher_invitation(req: Request):
    d = await body(req)
    with db() as c:
        invitation = get_valid_teacher_invite(c,d.get('token',''))
        existing = bool(one(c,'SELECT id FROM users WHERE email=?',(invitation['email'],)))
        return {'workspace':invitation['workspace_name'],'name':invitation['name'],
                'email':invitation['email'],'expires_at':invitation['expires_at'],
                'existing_account':existing}


@app.post('/api/public/teacher-invitations/accept')
async def accept_teacher_invitation(req: Request):
    d = await body(req)
    token = d.get('token','')
    password = d.get('password','')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            invitation = get_valid_teacher_invite(c,token)
            member = one(c,'SELECT id FROM users WHERE email=?',(invitation['email'],))
            if member:
                current = current_user(req,c)
                if not current or current['id'] != member['id']:
                    error('This email already has an account. Sign in using that email, then reopen your invitation.',401)
                user_id=member['id']
            else:
                if not isinstance(password,str) or not 14<=len(password)<=256:
                    error('Choose a password of 14–256 characters')
                user_id=uid()
                c.execute('INSERT INTO users VALUES (?,?,?,?,?)',
                          (user_id,invitation['name'],invitation['email'],password_hash(password),now()))
            existing=membership(c,user_id,invitation['workspace_id'])
            if existing:
                if existing['active']:
                    error('Already an active member of this workspace',409)
                c.execute("UPDATE memberships SET base_role='teacher',active=1 WHERE user_id=? AND workspace_id=?",
                          (user_id,invitation['workspace_id']))
            else:
                c.execute('INSERT INTO memberships VALUES (?,?,?,1)',
                          (invitation['workspace_id'],user_id,'teacher'))
            c.execute('UPDATE teacher_invitations SET accepted_at=? WHERE id=? AND accepted_at IS NULL',
                      (now(),invitation['id']))
            audit(c,invitation['workspace_id'],user_id,'teacher.invitation_accepted',
                  {'invitation_id':invitation['id'],'user_id':user_id})
            c.execute('COMMIT')
        except Exception:
            c.execute('ROLLBACK')
            raise
    return {'ok':True,'message':'Teacher access activated. Sign in to view your assigned classes.'}


@app.get('/join')
def teacher_invitation_page():
    return FileResponse(WEB/'join.html',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})


@app.get('/api/workspaces/{wid}/classes')
def list_classes(wid:str,req:Request):
    with db() as c:
        user=require_workspace(req,c,wid)
        mem=membership(c,user['id'],wid)
        if mem['base_role']=='student':
            return rows(c,'''SELECT DISTINCT cl.*, u.name teacher_name FROM classes cl
                             JOIN enrolments e ON e.class_id=cl.id JOIN learners l ON l.id=e.learner_id
                             LEFT JOIN users u ON cl.teacher_id=u.id
                             WHERE cl.workspace_id=? AND l.linked_user_id=? ORDER BY cl.title''',(wid,user['id']))
        allcls=rows(c,'''SELECT cl.*,u.name teacher_name FROM classes cl LEFT JOIN users u ON u.id=cl.teacher_id
                        WHERE cl.workspace_id=? ORDER BY cl.title''',(wid,))
        return [r for r in allcls if has_permission(c,user['id'],wid,'class.view',r['id']) or
                  has_permission(c,user['id'],wid,'class.manage',r['id'])]


@app.post('/api/workspaces/{wid}/classes/{cid}/assign-teacher')
async def assign_workspace_class_teacher(wid: str, cid: str, req: Request):
    d=await body(req)
    new_teacher_id=d.get('teacher_id')
    with db() as c:
        user=require_workspace(req,c,wid)
        if not is_platform_superadmin(c,user['id']):
            error('Only the platform Super Admin can assign teachers',403)
        check_workspace_writable(c,wid)
        cls=one(c,'SELECT * FROM classes WHERE id=? AND workspace_id=?',(cid,wid))
        if not cls:
            error('Class not found',404)
        teacher=one(c,'''SELECT u.id,u.name FROM users u JOIN memberships m ON m.user_id=u.id
                        WHERE u.id=? AND m.workspace_id=? AND m.active=1 AND m.base_role='teacher' ''',
                    (new_teacher_id,wid))
        if not teacher:
            error('Choose an active teacher in this workspace',400)
        slots=rows(c,'SELECT * FROM teaching_timetable WHERE workspace_id=? AND class_id=?',(wid,cid))
        for slot in slots:
            if timetable_overlap(c,wid,teacher['id'],slot['weekday'],slot['start_local'],slot['end_local'],slot['id']):
                error('Teacher already has a lesson overlapping this class timetable. Resolve the timetable conflict first.',409)
        c.execute('BEGIN IMMEDIATE')
        try:
            c.execute('UPDATE classes SET teacher_id=? WHERE id=? AND workspace_id=?',(teacher['id'],cid,wid))
            c.execute('UPDATE teaching_timetable SET teacher_id=? WHERE workspace_id=? AND class_id=?',
                      (teacher['id'],wid,cid))
            audit(c,wid,user['id'],'class.teacher_assigned',
                  {'class_id':cid,'new_teacher_id':teacher['id'],'old_teacher_id':cls['teacher_id']})
            c.execute('COMMIT')
        except Exception:
            c.execute('ROLLBACK')
            raise
    return {'ok':True,'message':'Teacher assigned to class and teaching timetable.'}


@app.post('/api/workspaces/{wid}/classes')
async def create_class(wid:str,req:Request):
    d=await body(req)
    title=clean_string(d.get('title',''),'Title')
    code=clean_string(d.get('code',''),'Code',32)
    teacher_email=(d.get('teacher_email') or '').strip().lower()
    with db() as c:
        user=require_workspace(req,c,wid)
        check_workspace_writable(c,wid)
        teacher=user['id']
        if membership(c,user['id'],wid)['base_role'] not in ('owner','admin','teacher'):
            error('Teacher access required',403)
        if teacher_email:
            if membership(c,user['id'],wid)['base_role']=='teacher' and not is_platform_superadmin(c,user['id']):
                error('Only administrators can assign a new class to another teacher',403)
            found=one(c,'SELECT id FROM users WHERE email=?',(teacher_email,))
            if not found or not membership(c,found['id'],wid):
                error('Teacher must already be a member of this workspace')
            teacher=found['id']
        cid=uid()
        try:
            c.execute('INSERT INTO classes VALUES (?,?,?,?,?,?)',(cid,wid,title,code,teacher,now()))
        except sqlite3.IntegrityError:
            error('Class code already exists in this workspace',409)
        audit(c,wid,user['id'],'class.created',{'class_id':cid,'title':title})
        return {'id':cid}


def valid_timetable_clock(value, label):
    if not isinstance(value,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value):
        error(f'{label} must use 24-hour HH:MM time',400)
    return value


def timetable_authorise(c, req, wid, class_id):
    user, cl = require_class(req,c,wid,class_id,'session.create')
    if not cl['teacher_id']:
        error('Assign a teacher to the class first',400)
    return user, cl


def timetable_slot_input(data):
    try: weekday=int(data.get('weekday',-1))
    except (TypeError,ValueError): error('Choose a valid weekday',400)
    if weekday not in range(7): error('Choose a valid weekday',400)
    start=valid_timetable_clock(data.get('start_local'),'Start time')
    end=valid_timetable_clock(data.get('end_local'),'End time')
    duration=(int(end[:2])*60+int(end[3:]))-(int(start[:2])*60+int(start[3:]))
    if not 5 <= duration <= 480: error('Lesson must be between 5 minutes and 8 hours and end on the same day',400)
    room=str(data.get('room','')).strip()
    if len(room)>80: error('Room name must be 80 characters or fewer',400)
    return weekday,start,end,room


def timetable_overlap(c,wid,teacher_id,weekday,start,end,except_id=''):
    return one(c,'''SELECT id FROM teaching_timetable
                    WHERE workspace_id=? AND teacher_id=? AND weekday=?
                      AND start_local<? AND end_local>? AND id<>? LIMIT 1''',
               (wid,teacher_id,weekday,end,start,except_id))


@app.get('/api/workspaces/{wid}/timetable')
def get_timetable(wid:str,req:Request,include_all:bool=False):
    with db() as c:
        user=require_workspace(req,c,wid)
        w=one(c,'SELECT timezone FROM workspaces WHERE id=?',(wid,))
        try: current_day=datetime.now(ZoneInfo(w['timezone'])).date().isoformat()
        except (KeyError,ValueError): current_day=datetime.now(timezone.utc).date().isoformat()
        if include_all and not (membership(c,user['id'],wid)['base_role'] in ('owner','admin') or is_platform_superadmin(c,user['id'])):
            error('Only an administrator can view all teacher timetables',403)
        records=rows(c,'''SELECT t.*, cl.title class_title, cl.code class_code, u.name teacher_name
                       FROM teaching_timetable t JOIN classes cl ON cl.id=t.class_id
                       JOIN users u ON u.id=t.teacher_id
                       WHERE t.workspace_id=? ORDER BY t.weekday,t.start_local''',(wid,))
        if not include_all:
            records=[slot for slot in records if slot['teacher_id']==user['id']]
        return {'today':current_day,'timezone':w['timezone'],'slots':records}


@app.post('/api/workspaces/{wid}/timetable')
async def add_timetable_slot(wid:str,req:Request):
    data=await body(req)
    class_id=clean_string(data.get('class_id'),'Class ID',80)
    weekday,start,end,room=timetable_slot_input(data)
    with db() as c:
        user,cl=timetable_authorise(c,req,wid,class_id)
        check_workspace_writable(c,wid)
        # Concurrency-safe in SQLite; PostgreSQL conflict checks are protected by a
        # transaction and the exact-slot uniqueness constraint.
        c.execute('BEGIN IMMEDIATE')
        try:
            if timetable_overlap(c,wid,cl['teacher_id'],weekday,start,end):
                error('This teacher already has a lesson during that time',409)
            slot_id=uid()
            c.execute('INSERT INTO teaching_timetable VALUES (?,?,?,?,?,?,?,?,?)',
                      (slot_id,wid,class_id,cl['teacher_id'],weekday,start,end,room,now()))
            audit(c,wid,user['id'],'timetable.slot_created',
                  {'slot_id':slot_id,'class_id':class_id,'weekday':weekday,'start':start,'end':end})
            c.execute('COMMIT')
        except sqlite3.IntegrityError:
            c.execute('ROLLBACK'); error('This timetable slot already exists',409)
        except Exception:
            c.execute('ROLLBACK');raise
        return {'id':slot_id}


@app.delete('/api/workspaces/{wid}/timetable/{slot_id}')
def delete_timetable_slot(wid:str,slot_id:str,req:Request):
    with db() as c:
        user=require_workspace(req,c,wid)
        slot=one(c,'SELECT * FROM teaching_timetable WHERE id=? AND workspace_id=?',(slot_id,wid))
        if not slot: error('Timetable slot not found',404)
        require_class(req,c,wid,slot['class_id'],'session.create')
        check_workspace_writable(c,wid)
        c.execute('DELETE FROM teaching_timetable WHERE id=? AND workspace_id=?',(slot_id,wid))
        audit(c,wid,user['id'],'timetable.slot_removed',{'slot_id':slot_id,'class_id':slot['class_id']})
        return {'ok':True}


@app.get('/api/workspaces/{wid}/learners')
def list_learners(wid:str,req:Request,class_id:str|None=None):
    with db() as c:
        user=require_workspace(req,c,wid)
        if class_id:
            require_class(req,c,wid,class_id,'roster.view')
            return rows(c,'''SELECT l.*,le.email registered_email FROM learners l JOIN enrolments e ON e.learner_id=l.id
                             LEFT JOIN learner_emails le ON le.learner_id=l.id
                             WHERE e.class_id=? AND l.workspace_id=? ORDER BY l.name''',(class_id,wid))
        if membership(c,user['id'],wid)['base_role']=='student':
            return rows(c,'SELECT * FROM learners WHERE workspace_id=? AND linked_user_id=?',(wid,user['id']))
        if not has_permission(c,user['id'],wid,'roster.manage'):
            error('Choose an assigned class to view its roster',403)
        return rows(c,'SELECT l.*,le.email registered_email FROM learners l LEFT JOIN learner_emails le ON le.learner_id=l.id WHERE l.workspace_id=? ORDER BY l.name',(wid,))


@app.post('/api/workspaces/{wid}/learners')
async def add_learner(wid:str,req:Request):
    d=await body(req)
    name=clean_string(d.get('name',''),'Learner name')
    code=clean_string(d.get('student_code',''),'Student code',50)
    linked=(d.get('linked_email') or '').strip().lower()
    registered_email=str(d.get('registered_email') or '').strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',registered_email) or len(registered_email)>254:
        error('Assign a valid, unique student email address before creating a roster entry')
    if linked:
        error('Student accounts are no longer used. Add a roster-only student without a login.',400)
    class_id=d.get('class_id')
    with db() as c:
        user=require_workspace(req,c,wid)
        check_workspace_writable(c,wid)
        if not class_id:
            error('Select a class for this student',400)
        require_class(req,c,wid,class_id,'roster.view')
        linked_id=None
        if linked:
            person=one(c,'SELECT * FROM users WHERE email=?',(linked,))
            if not person or not membership(c,person['id'],wid):
                error('Linked account must already be a workspace member')
            linked_id=person['id']
            if one(c,'SELECT id FROM learners WHERE workspace_id=? AND linked_user_id=?',(wid,linked_id)):
                error('This account is already linked to a learner profile',409)
        sid=uid()
        c.execute('BEGIN IMMEDIATE')
        try:
            c.execute('INSERT INTO learners VALUES (?,?,?,?,?,?)',(sid,wid,name,code,linked_id,now()))
            c.execute('INSERT INTO learner_emails VALUES (?,?,?)',(sid,wid,registered_email))
            cls=one(c,'SELECT id FROM classes WHERE id=? AND workspace_id=?',(class_id,wid))
            if not cls: error('Unknown class',404)
            c.execute('INSERT INTO enrolments VALUES (?,?)',(class_id,sid))
            audit(c,wid,user['id'],'learner.created',{'learner_id':sid,'class_id':class_id,'email_assigned':True})
            c.execute('COMMIT')
        except sqlite3.IntegrityError:
            c.execute('ROLLBACK')
            error('Student ID or assigned email is already in use',409)
        except Exception:
            c.execute('ROLLBACK')
            raise
        return {'id':sid}


@app.post('/api/workspaces/{wid}/learners/{learner_id}/registered-email')
async def update_registered_email(wid:str,learner_id:str,req:Request):
    d=await body(req)
    email=str(d.get('email','')).strip().lower()
    cid=clean_string(d.get('class_id',''),'Class ID',80)
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or len(email)>254:
        error('Enter a valid assigned email address')
    with db() as c:
        user,cl=require_class(req,c,wid,cid,'roster.view')
        check_workspace_writable(c,wid)
        learner=one(c,'SELECT l.id FROM learners l JOIN enrolments e ON e.learner_id=l.id WHERE l.id=? AND l.workspace_id=? AND e.class_id=?',(learner_id,wid,cid))
        if not learner: error('Student not enrolled in this class',404)
        existing=one(c,'SELECT email FROM learner_emails WHERE learner_id=?',(learner_id,))
        if existing and existing['email'].lower()==email:
            return {'ok':True,'changed':False}
        c.execute('BEGIN IMMEDIATE')
        try:
            if existing:
                c.execute('UPDATE learner_emails SET email=? WHERE learner_id=?',(email,learner_id))
            else:
                c.execute('INSERT INTO learner_emails VALUES (?,?,?)',(learner_id,wid,email))
            # An OTP sent to the previous recipient must stop working immediately.
            c.execute('DELETE FROM checkin_email_challenges WHERE learner_id=?',(learner_id,))
            audit(c,wid,user['id'],'roster.email_updated',{'learner_id':learner_id,'class_id':cid})
            c.execute('COMMIT')
        except sqlite3.IntegrityError:
            c.execute('ROLLBACK')
            error('Email address is already assigned to another student in this workspace',409)
        except Exception:
            c.execute('ROLLBACK')
            raise
    return {'ok':True,'changed':True}


@app.post('/api/workspaces/{wid}/classes/{cid}/allowed-emails')
async def import_class_allowed_emails(wid:str,cid:str,req:Request):
    """Assign roster-bound OTP recipients in one atomic teacher-controlled batch.

    Input is a two-column CSV (Student ID, Email), optionally with a header.
    Only existing learners enrolled in this class can receive an email; the
    submitted list never authorises an arbitrary address at check-in time.
    """
    d=await body(req)
    raw=d.get('csv','')
    if not isinstance(raw,str) or not raw.strip() or len(raw.encode('utf-8'))>60000:
        error('Paste a CSV list of Student ID,Email (maximum 60 KB)',400)
    try:
        parsed=list(csv.reader(io.StringIO(raw),strict=True))
    except (csv.Error,UnicodeError):
        error('Could not parse CSV: check quotes and separators',400)
    parsed=[r for r in parsed if any(cell.strip() for cell in r)]
    if parsed and len(parsed[0])==2 and parsed[0][0].strip().lower().replace(' ','_') in ('student_id','student_code','id') and parsed[0][1].strip().lower() in ('email','assigned_email'):
        parsed=parsed[1:]
    if not 1<=len(parsed)<=300:
        error('Paste between 1 and 300 students per import',400)
    updates=[]
    ids=set();emails=set()
    for n,values in enumerate(parsed,1):
        if len(values)!=2:
            error(f'Row {n} must contain exactly Student ID, Email',400)
        student_code=values[0].strip().upper()
        email=values[1].strip().lower()
        if not 1<=len(student_code)<=50:
            error(f'Row {n} has an invalid student ID',400)
        if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or len(email)>254:
            error(f'Row {n} has an invalid email address',400)
        if student_code in ids:
            error(f'Student ID {student_code} appears more than once',400)
        if email in emails:
            error(f'Email address on row {n} appears more than once',400)
        ids.add(student_code);emails.add(email)
        updates.append((student_code,email))
    with db() as c:
        user,cl=require_class(req,c,wid,cid,'roster.view')
        check_workspace_writable(c,wid)
        c.execute('BEGIN IMMEDIATE')
        try:
            roster=rows(c,'''SELECT l.id,l.student_code,le.email FROM learners l
                             JOIN enrolments e ON e.learner_id=l.id
                             LEFT JOIN learner_emails le ON le.learner_id=l.id
                             WHERE l.workspace_id=? AND e.class_id=?''',(wid,cid))
            by_code={}
            for learner in roster:
                key=learner['student_code'].upper()
                if key in by_code:
                    error('Class has ambiguous student IDs. Contact your administrator.',409)
                by_code[key]=learner
            changes=[]
            for student_code,email in updates:
                learner=by_code.get(student_code)
                if not learner:
                    error(f'{student_code} is not enrolled in this class. Add the student to the roster first.',400)
                other=one(c,'SELECT learner_id FROM learner_emails WHERE workspace_id=? AND LOWER(email)=?',(wid,email))
                if other and other['learner_id']!=learner['id']:
                    error(f'Email for {student_code} is already assigned to another student',409)
                if not learner['email'] or learner['email'].lower()!=email:
                    changes.append((learner['id'],email, bool(learner['email'])))
            for learner_id,email,has_email in changes:
                if has_email:
                    c.execute('UPDATE learner_emails SET email=? WHERE learner_id=?',(email,learner_id))
                else:
                    c.execute('INSERT INTO learner_emails VALUES (?,?,?)',(learner_id,wid,email))
                c.execute('DELETE FROM checkin_email_challenges WHERE learner_id=?',(learner_id,))
            audit(c,wid,user['id'],'roster.allowed_emails_imported',
                  {'class_id':cid,'submitted':len(updates),'changed':len(changes)})
            c.execute('COMMIT')
        except sqlite3.IntegrityError:
            c.execute('ROLLBACK')
            error('One or more emails are already assigned to another student',409)
        except Exception:
            c.execute('ROLLBACK')
            raise
    return {'ok':True,'submitted':len(updates),'changed':len(changes),'unchanged':len(updates)-len(changes)}


@app.post('/api/workspaces/{wid}/enrol')
async def enrol(wid:str,req:Request):
    d=await body(req)
    with db() as c:
        user=require_workspace(req,c,wid,'roster.manage')
        check_workspace_writable(c,wid)
        cls=one(c,'SELECT * FROM classes WHERE id=? AND workspace_id=?',(d.get('class_id'),wid))
        learner=one(c,'SELECT * FROM learners WHERE id=? AND workspace_id=?',(d.get('learner_id'),wid))
        if not cls or not learner: error('Invalid class or learner')
        c.execute('INSERT OR IGNORE INTO enrolments VALUES (?,?)',(cls['id'],learner['id']))
        audit(c,wid,user['id'],'roster.enrolled',{'class_id':cls['id'],'learner_id':learner['id']})
        return {'ok':True}


@app.get('/api/workspaces/{wid}/sessions')
def list_sessions(wid:str,req:Request,class_id:str|None=None):
    with db() as c:
        user=require_workspace(req,c,wid)
        if membership(c,user['id'],wid)['base_role']=='student':
            return rows(c,'''SELECT DISTINCT s.*,cl.title class_title FROM class_sessions s
                             JOIN classes cl ON cl.id=s.class_id JOIN enrolments e ON e.class_id=cl.id
                             JOIN learners l ON l.id=e.learner_id
                             WHERE s.workspace_id=? AND s.state<>'cancelled' AND l.linked_user_id=? ORDER BY s.starts_at DESC''',(wid,user['id']))
        result=rows(c,'''SELECT s.*,cl.title class_title FROM class_sessions s
                         JOIN classes cl ON cl.id=s.class_id WHERE s.workspace_id=? AND s.state<>'cancelled'
                         ORDER BY s.starts_at DESC LIMIT 150''',(wid,))
        return [s for s in result if (not class_id or s['class_id']==class_id) and
                (has_permission(c,user['id'],wid,'class.view',s['class_id']) or
                 has_permission(c,user['id'],wid,'session.manage',s['class_id']))]


@app.post('/api/workspaces/{wid}/sessions')
async def create_session(wid:str,req:Request):
    d=await body(req)
    cid=d.get('class_id')
    title=clean_string(d.get('title','Attendance session'),'Session title')
    duration=int(d.get('duration_min',60))
    if not 5 <= duration <= 480: error('Duration must be 5–480 minutes')
    start=datetime.now(timezone.utc)
    if d.get('starts_at'):
        try: start=parse_time(d['starts_at'])
        except Exception: error('Invalid session start timestamp')
    if start<datetime.now(timezone.utc)-timedelta(hours=2):
        error('Cannot pre-create a session in the distant past')
    with db() as c:
        user,cl=require_class(req,c,wid,cid,'session.create')
        check_workspace_writable(c,wid)
        sid=uid(); end=start+timedelta(minutes=duration)
        starts_at=start.isoformat(timespec='seconds'); ends_at=end.isoformat(timespec='seconds')
        c.execute('BEGIN IMMEDIATE')
        try:
            if one(c, """SELECT id FROM class_sessions WHERE workspace_id=? AND class_id=?
                         AND starts_at=? AND ends_at=? AND state<>'cancelled' LIMIT 1""",
                   (wid,cid,starts_at,ends_at)):
                error('An attendance session already exists for this class and time. Delete the accidental duplicate or use the existing session.',409)
            c.execute('INSERT INTO class_sessions VALUES (?,?,?,?,?,?,?,?,?)',
                      (sid,wid,cid,title,starts_at,ends_at,
                       'open' if start<=datetime.now(timezone.utc) else 'scheduled',user['id'],now()))
            c.execute('INSERT INTO challenges VALUES (?,?,?,?)',(uid(),sid,secrets.token_hex(20),now()))
            audit(c,wid,user['id'],'session.created',{'session_id':sid,'class_id':cid,'starts_at':start.isoformat()})
            c.execute('COMMIT')
        except Exception:
            c.execute('ROLLBACK');raise
        return {'id':sid}


@app.post('/api/sessions/{sid}/stop')
def stop_attendance(sid: str, req: Request):
    """Stop new QR check-ins now; preserve submissions for review and manual marking."""
    with db() as c:
        user, sess = require_session(req, c, sid, 'session.manage')
        check_workspace_writable(c, sess['workspace_id'])
        if sess['state'] == 'closed':
            return {'ok': True, 'already_stopped': True, 'message': 'Attendance is already stopped.'}
        if sess['state'] not in ('open', 'scheduled'):
            error('This attendance session cannot be stopped.', 409)
        c.execute('BEGIN IMMEDIATE')
        try:
            c.execute("UPDATE class_sessions SET state='closed' WHERE id=? AND state IN ('open','scheduled')", (sid,))
            audit(c, sess['workspace_id'], user['id'], 'session.stopped', {'session_id': sid, 'previous_state': sess['state']})
            c.execute('COMMIT')
        except Exception:
            c.execute('ROLLBACK')
            raise
        return {'ok': True, 'message': 'Attendance stopped. New check-ins are disabled; existing submissions remain available for review.'}


@app.delete('/api/sessions/{sid}')
def delete_empty_attendance_session(sid:str,req:Request):
    """Remove a mistaken attendance window from the timetable without losing any history."""
    with db() as c:
        user,s=require_session(req,c,sid,'session.manage')
        check_workspace_writable(c,s['workspace_id'])
        c.execute('BEGIN IMMEDIATE')
        try:
            # Students may have already started an OTP flow. Never hide a session
            # with student claims, issued email codes, photos or attendance records.
            for table in ('attendance','claims','selfie_checkins','appeals','checkin_email_challenges'):
                if one(c,f'SELECT 1 AS found FROM {table} WHERE session_id=? LIMIT 1',(sid,)):
                    error('This session already has student activity or attendance records. It cannot be deleted; use an audited correction instead.',409)
            if one(c,"SELECT state FROM class_sessions WHERE id=? AND state='cancelled'",(sid,)):
                error('This attendance session was already deleted',410)
            c.execute("UPDATE class_sessions SET state='cancelled' WHERE id=?",(sid,))
            audit(c,s['workspace_id'],user['id'],'session.deleted',
                  {'session_id':sid,'class_id':s['class_id'],'title':s['title'],
                   'starts_at':s['starts_at'],'ends_at':s['ends_at'],
                   'preserved_for_audit':True})
            c.execute('COMMIT')
        except Exception:
            c.execute('ROLLBACK');raise
    return {'ok':True,'message':'Attendance session removed from the timetable.'}


@app.get('/api/sessions/{sid}')
def get_session(sid:str,req:Request):
    with db() as c:
        user,s=require_session(req,c,sid,'class.view')
        ws=one(c,'SELECT grace_hours FROM workspaces WHERE id=?',(s['workspace_id'],))
        ch=one(c,'SELECT nonce FROM challenges WHERE session_id=?',(sid,))
        roster=rows(c,'''SELECT l.id,l.name,l.student_code,le.email registered_email,a.status,a.source,a.finalised FROM enrolments e
                         JOIN learners l ON e.learner_id=l.id LEFT JOIN learner_emails le ON le.learner_id=l.id LEFT JOIN attendance a
                           ON a.session_id=? AND a.learner_id=l.id
                         WHERE e.class_id=? ORDER BY l.name''',(sid,s['class_id']))
        claims=rows(c,'SELECT learner_id,status,reason,received_at FROM claims WHERE session_id=? ORDER BY received_at DESC',(sid,))
        return {'session':s,'roster':roster,'claims':claims,
                'token':claim_token(sid,ch['nonce']),
                'deadline':(parse_time(s['ends_at'])+timedelta(hours=ws['grace_hours'])).isoformat()}


@app.get('/api/sessions/{sid}/qr.png')
def qr_image(sid:str,req:Request):
    with db() as c:
        require_session(req,c,sid,'class.view')
        ch=one(c,'SELECT nonce FROM challenges WHERE session_id=?',(sid,))
        if not ch: error('Challenge not found',404)
        token=claim_token(sid,ch['nonce'])
    # Contains a link that can be opened by a native camera as an offline-capable PWA navigation.
    url=f'{str(req.base_url).rstrip("/")}/?qr={quote(token)}'
    qr=qrcode.QRCode(box_size=6,border=2,error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url);qr.make(fit=True)
    im=qr.make_image(fill_color='#12213c',back_color='white')
    buf=io.BytesIO();im.save(buf,format='PNG')
    return Response(buf.getvalue(),media_type='image/png',headers={'Cache-Control':'no-store'})


@app.post('/api/sessions/{sid}/manual')
async def manual(sid:str,req:Request):
    d=await body(req)
    learner_id=d.get('learner_id');status=d.get('status','present')
    if status not in ('present','absent','late','excused'):error('Invalid attendance status')
    note=str(d.get('note',''))[:400]
    with db() as c:
        user,s=require_session(req,c,sid,'attendance.manual')
        check_workspace_writable(c,s['workspace_id'])
        if not one(c,'SELECT learner_id FROM enrolments WHERE class_id=? AND learner_id=?',
                   (s['class_id'],learner_id)):error('Learner not enrolled',404)
        existing=one(c,'SELECT * FROM attendance WHERE session_id=? AND learner_id=?',(sid,learner_id))
        if existing and existing['finalised']:
            error('This record was finalised. Use documented correction workflow.',409)
        c.execute('''INSERT INTO attendance VALUES (?,?,?,?,?,?,?)
                     ON CONFLICT(session_id,learner_id) DO UPDATE SET
                     status=excluded.status,source=excluded.source,decided_by=excluded.decided_by,
                     updated_at=excluded.updated_at''',
                  (sid,learner_id,status,'manual',0,user['id'],now()))
        audit(c,s['workspace_id'],user['id'],'attendance.manual',{'session_id':sid,'learner_id':learner_id,
               'from':existing['status'] if existing else None,'to':status,'note':note})
        return {'ok':True}


@app.post('/api/sessions/{sid}/reconcile')
async def reconcile(sid:str,req:Request):
    d=await body(req)
    items=d.get('items')
    if not isinstance(items,list) or not (1<=len(items)<=150):
        error('Provide 1–150 reconciliation items')
    with db() as c:
        user,s=require_session(req,c,sid,'attendance.reconcile')
        check_workspace_writable(c,s['workspace_id'])
        w=one(c,'SELECT reconciliation_hours,grace_hours FROM workspaces WHERE id=?',(s['workspace_id'],))
        if parse_time(s['ends_at'])+timedelta(hours=w['grace_hours'])>datetime.now(timezone.utc):
            error('QR grace period is still active; reconcile after it expires',409)
        unique=set();validated=[]
        for item in items:
            learner=item.get('learner_id'); status=item.get('status')
            if learner in unique or status not in ('present','absent','late','excused'):
                error('Invalid or duplicated reconciliation item')
            unique.add(learner)
            if not one(c,'SELECT 1 FROM enrolments WHERE class_id=? AND learner_id=?',(s['class_id'],learner)):
                error('Learner not enrolled')
            previous=one(c,'SELECT * FROM attendance WHERE session_id=? AND learner_id=?',(sid,learner))
            if previous and previous['finalised']:
                error('Finalised record requires a separate amendment process',409)
            unresolved=one(c,'''SELECT 1 FROM appeals WHERE session_id=? AND learner_id=? AND status='open' ''',(sid,learner))
            if unresolved and len(items)>1:
                error('Open appeals require individual review, not batch finalisation',409)
            validated.append((learner,status,previous))
        note=clean_string(d.get('note','Reconciled by authorised staff'),'Reason',400)
        c.execute('BEGIN IMMEDIATE')
        try:
            for learner,status,previous in validated:
                c.execute('''INSERT INTO attendance VALUES (?,?,?,?,?,?,?)
                             ON CONFLICT(session_id,learner_id) DO UPDATE SET
                             status=excluded.status,source=excluded.source,finalised=1,
                             decided_by=excluded.decided_by,updated_at=excluded.updated_at''',
                          (sid,learner,status,'reconciliation',1,user['id'],now()))
                audit(c,s['workspace_id'],user['id'],'attendance.finalised',{'session_id':sid,'learner_id':learner,
                     'previous':previous['status'] if previous else 'unconfirmed','new':status,'reason':note})
            c.execute('COMMIT')
        except Exception:
            c.execute('ROLLBACK');raise
        return {'ok':True,'count':len(validated)}


def submit_claim(c,user,token,claim_id,device_at=None):
    if not isinstance(claim_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,100}',claim_id):
        error('Invalid claim ID')
    previous=one(c,'SELECT id,status,reason FROM claims WHERE id=?',(claim_id,))
    if previous:
        # Idempotence must not leak other users' claim outcomes.
        if one(c,'SELECT 1 FROM claims WHERE id=? AND user_id=?',(claim_id,user['id'])):
            return {'id':claim_id,'status':previous['status'],'reason':previous['reason'],'duplicate':True}
        error('Claim ID already in use',409)
    sid=verify_claim_token(c,token)
    s=one(c,'SELECT * FROM class_sessions WHERE id=?',(sid,))
    w=one(c,'SELECT * FROM workspaces WHERE id=?',(s['workspace_id'],))
    mem=membership(c,user['id'],s['workspace_id'])
    if not mem:
        error('This attendance session belongs to another workspace',403)
    learner=one(c,'''SELECT l.id FROM learners l JOIN enrolments e ON l.id=e.learner_id
                     WHERE e.class_id=? AND l.workspace_id=? AND l.linked_user_id=?''',
                (s['class_id'],s['workspace_id'],user['id']))
    if not learner:
        error('No enrolled learner profile is linked to your account',403)
    deadline=parse_time(s['ends_at'])+timedelta(hours=w['grace_hours'])
    server_time=datetime.now(timezone.utc)
    status='accepted';reason='QR claim validated and accepted by institution policy; physical presence not independently proven'
    if server_time>deadline:
        status='review';reason='Received after synchronisation grace period'
    if server_time<parse_time(s['starts_at'])-timedelta(minutes=30):
        status='review';reason='Claim received before permitted session window'
    existing=one(c,'SELECT * FROM attendance WHERE session_id=? AND learner_id=?',(sid,learner['id']))
    if existing and existing['finalised']:
        status='review';reason='Attendance already finalised; correction review required'
    if existing and existing['status'] in ('present','late') and existing['source'] in ('qr','offline_qr'):
        status='review';reason='Already checked in; potential duplicate'
    digest=hashlib.sha256(token.encode()).hexdigest()
    c.execute('INSERT INTO claims VALUES (?,?,?,?,?,?,?,?,?)',
              (claim_id,sid,learner['id'],user['id'],digest,str(device_at or '')[:70],now(),status,reason))
    if status=='accepted':
        c.execute('''INSERT INTO attendance VALUES (?,?,?,?,?,?,?)
                     ON CONFLICT(session_id,learner_id) DO UPDATE SET
                     status=excluded.status,source=excluded.source,decided_by=excluded.decided_by,
                     updated_at=excluded.updated_at''',
                  (sid,learner['id'],'present','offline_qr',0,user['id'],now()))
    audit(c,s['workspace_id'],user['id'],'checkin.'+status,{'session_id':sid,'claim_id':claim_id,
          'learner_id':learner['id'],'received_at':now(),'device_reported_at':str(device_at or '')[:70],
          'reason':reason})
    return {'id':claim_id,'status':status,'reason':reason,'session_id':sid}


@app.post('/api/checkins')
async def checkins(req:Request):
    d=await body(req)
    token=d.get('token','');claim_id=d.get('claim_id','')
    with db() as c:
        user=require_user(req,c)
        c.execute('BEGIN IMMEDIATE')
        result=submit_claim(c,user,token,claim_id,d.get('device_at'))
        c.execute('COMMIT')
        return result


@app.post('/api/checkins/batch')
async def batch_checkins(req:Request):
    d=await body(req)
    items=d.get('items',[])
    if not isinstance(items,list) or len(items)>50:error('Batch must have 0–50 claims')
    with db() as c:
        user=require_user(req,c)
        results=[]
        for item in items:
            if not isinstance(item,dict):
                results.append({'id':None,'status':'rejected','reason':'Expected a claim object'})
                continue
            c.execute('BEGIN IMMEDIATE')
            try:
                results.append(submit_claim(c,user,item.get('token'),item.get('claim_id'),item.get('device_at')))
                c.execute('COMMIT')
            except HTTPException as exc:
                c.execute('ROLLBACK')
                results.append({'id':item.get('claim_id'),'status':'rejected','reason':exc.detail})
            except Exception:
                c.execute('ROLLBACK')
                raise
        return {'results':results}


@app.get('/api/workspaces/{wid}/my-attendance')
def my_attendance(wid:str,req:Request):
    error('Student account check-in is retired. Use the teacher QR and selfie check-in page.',410)
    with db() as c:
        user=require_workspace(req,c,wid)
        learner=one(c,'SELECT * FROM learners WHERE workspace_id=? AND linked_user_id=?',(wid,user['id']))
        if not learner:
            return {'learner':None,'entries':[],'summary':None}
        entries=rows(c,'''SELECT s.id session_id,s.title,s.starts_at,s.ends_at,cl.title class_title,
                          COALESCE(a.status,'unconfirmed') status,a.source,a.finalised
                          FROM class_sessions s JOIN classes cl ON cl.id=s.class_id
                          JOIN enrolments e ON e.class_id=s.class_id
                          LEFT JOIN attendance a ON a.session_id=s.id AND a.learner_id=e.learner_id
                          WHERE s.workspace_id=? AND e.learner_id=?
                          ORDER BY s.starts_at DESC''',(wid,learner['id']))
        eligible=[e for e in entries if parse_time(e['starts_at'])<=datetime.now(timezone.utc)]
        p=sum(e['status'] in ('present','late') for e in eligible)
        unresolved=sum(e['status']=='unconfirmed' for e in eligible)
        n=len(eligible)
        return {'learner':learner,'entries':entries,
                'summary':{'total':n,'present':p,'unconfirmed':unresolved,
                           'lower_pct':round(100*p/n,1) if n else None,
                           'upper_pct':round(100*(p+unresolved)/n,1) if n else None}}


@app.post('/api/appeals')
async def create_appeal(req:Request):
    error('Student account check-in is retired. Use the teacher QR and selfie check-in page.',410)
    d=await body(req)
    sid=d.get('session_id');reason=clean_string(d.get('reason',''),'Reason',1000)
    with db() as c:
        user=require_user(req,c)
        s=one(c,'SELECT * FROM class_sessions WHERE id=?',(sid,))
        if not s or not membership(c,user['id'],s['workspace_id']):error('Session not available',404)
        learner=one(c,'''SELECT l.id FROM learners l JOIN enrolments e ON l.id=e.learner_id
                         WHERE e.class_id=? AND l.linked_user_id=? AND l.workspace_id=?''',
                    (s['class_id'],user['id'],s['workspace_id']))
        if not learner:error('You cannot appeal for this learner',403)
        if one(c,'SELECT id FROM appeals WHERE session_id=? AND learner_id=? AND status=?',
               (sid,learner['id'],'open')):error('An appeal is already open',409)
        aid=uid()
        c.execute('INSERT INTO appeals VALUES (?,?,?,?,?,?,?,?,?,?)',
                  (aid,s['workspace_id'],sid,learner['id'],user['id'],reason,'open',None,None,now()))
        audit(c,s['workspace_id'],user['id'],'appeal.created',{'appeal_id':aid,'session_id':sid})
        return {'id':aid}


@app.get('/api/workspaces/{wid}/appeals')
def list_appeals(wid:str,req:Request):
    with db() as c:
        user=require_workspace(req,c,wid)
        result=rows(c,'''SELECT a.*,l.name learner_name,s.title session_title,s.class_id
                         FROM appeals a JOIN learners l ON l.id=a.learner_id JOIN class_sessions s ON s.id=a.session_id
                         WHERE a.workspace_id=? ORDER BY a.created_at DESC''',(wid,))
        if membership(c,user['id'],wid)['base_role']=='student':
            return [a for a in result if a['requested_by']==user['id']]
        return [a for a in result if has_permission(c,user['id'],wid,'attendance.reconcile',a['class_id']) or
                has_permission(c,user['id'],wid,'appeals.review',a['class_id'])]


@app.post('/api/appeals/{aid}/review')
async def review_appeal(aid:str,req:Request):
    d=await body(req)
    decision=d.get('decision')
    if decision not in ('approved','rejected'):error('Invalid decision')
    reason=clean_string(d.get('reason',''),'Decision reason',400)
    with db() as c:
        a=one(c,'SELECT * FROM appeals WHERE id=?',(aid,))
        if not a or a['status']!='open':error('Appeal not open',404)
        s=one(c,'SELECT * FROM class_sessions WHERE id=?',(a['session_id'],))
        user=require_workspace(req,c,a['workspace_id'],'appeals.review',s['class_id'])
        rec=one(c,'SELECT * FROM attendance WHERE session_id=? AND learner_id=?',(a['session_id'],a['learner_id']))
        is_self_review = bool(rec and rec['decided_by']==user['id'] and
                              one(c,'SELECT kind FROM workspaces WHERE id=?',(a['workspace_id'],))['kind']!='educator')
        superadmin_override = is_self_review and is_platform_superadmin(c,user['id'])
        if is_self_review and not superadmin_override:
            error('Appeal must be reviewed by a different authorised person',403)
        if decision=='approved':
            target=d.get('new_status')
            if target not in ('present','absent','late','excused'):
                error('New attendance status required for approved appeal')
            c.execute('''INSERT INTO attendance VALUES (?,?,?,?,?,?,?)
                         ON CONFLICT(session_id,learner_id) DO UPDATE SET status=excluded.status,
                         source=excluded.source,finalised=1,decided_by=excluded.decided_by,updated_at=excluded.updated_at''',
                      (a['session_id'],a['learner_id'],target,'appeal',1,user['id'],now()))
            audit(c,a['workspace_id'],user['id'],'attendance.amended',{'session_id':a['session_id'],
                     'learner_id':a['learner_id'],'previous':rec['status'] if rec else 'unconfirmed',
                     'new':target,'appeal':aid,'reason':reason})
        c.execute('UPDATE appeals SET status=?,decision=?,decided_by=? WHERE id=?',(decision,reason,user['id'],aid))
        audit(c,a['workspace_id'],user['id'],'appeal.reviewed',{'appeal_id':aid,'decision':decision,'reason':reason,
                                                              'superadmin_override':superadmin_override})
        return {'ok':True}


@app.get('/api/workspaces/{wid}/reports.csv')
def report_csv(wid:str,req:Request):
    with db() as c:
        user=require_workspace(req,c,wid)
        # A student cannot initiate workspace-wide reports.
        if membership(c,user['id'],wid)['base_role']=='student':
            error('Attendance report export is restricted to authorised staff',403)
        s=rows(c,'''SELECT sess.*,cl.title class_title FROM class_sessions sess
                    JOIN classes cl ON cl.id=sess.class_id WHERE sess.workspace_id=? ORDER BY sess.starts_at''',(wid,))
        items=[]
        for sess in s:
            if not has_permission(c,user['id'],wid,'attendance.report',sess['class_id']):continue
            data=rows(c,'''SELECT l.student_code,l.name,COALESCE(a.status,'unconfirmed') status,
                           COALESCE(a.source,'none') source FROM enrolments e
                           JOIN learners l ON l.id=e.learner_id LEFT JOIN attendance a
                           ON a.session_id=? AND a.learner_id=l.id WHERE e.class_id=?''',(sess['id'],sess['class_id']))
            for item in data:
                items.append([sess['class_title'],sess['title'],sess['starts_at'],item['student_code'],item['name'],item['status'],item['source']])
        out=io.StringIO()
        writer=csv.writer(out)
        writer.writerow(['Class','Session','Starts UTC','Student Code','Learner','Attendance','Source'])
        writer.writerows([[csv_safe(value) for value in row] for row in items])
        audit(c,wid,user['id'],'report.exported',{'rows':len(items)})
        return Response(content=out.getvalue(),media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition':'attachment; filename="attendease-attendance.csv"',
                                 'Cache-Control':'no-store'})


@app.get('/api/workspaces/{wid}/admin/approvals')
def superadmin_approval_queue(wid: str, req: Request):
    """Internal approval queue, scoped to the member workspace; no photos or consent bypass."""
    with db() as c:
        user = require_workspace(req,c,wid)
        if not is_platform_superadmin(c,user['id']):
            error('Platform Super Admin role required',403)
        drafts = rows(c, """SELECT d.id,d.name,d.created_by,d.created_at,u.name author
                           FROM role_drafts d JOIN users u ON u.id=d.created_by
                           WHERE d.workspace_id=? AND d.status='pending' ORDER BY d.created_at""", (wid,))
        appeals = rows(c, """SELECT a.id,a.session_id,a.learner_id,a.reason,a.created_at,
                            l.name learner_name,s.title session_title
                            FROM appeals a JOIN class_sessions s ON s.id=a.session_id
                            JOIN learners l ON l.id=a.learner_id
                            WHERE a.workspace_id=? AND a.status='open'
                            ORDER BY a.created_at""", (wid,))
        selfie_queue = rows(c, """SELECT sc.id,sc.session_id,sc.status,sc.created_at,
                                  l.name learner_name,l.student_code,s.title session_title
                                  FROM selfie_checkins sc JOIN class_sessions s ON s.id=sc.session_id
                                  JOIN learners l ON l.id=sc.learner_id
                                  WHERE s.workspace_id=? AND sc.status IN ('provisional','flagged')
                                  ORDER BY sc.created_at""", (wid,))
        return {'role_drafts':drafts,'appeals':appeals,'selfie_checkins':selfie_queue,
                'notice':'Approvals apply only to internal workspace workflows. Privacy consent and independent institution verification are never implied.'}


@app.get('/api/workspaces/{wid}/roles')
def get_roles(wid:str,req:Request):
    with db() as c:
        user=require_workspace(req,c,wid)
        if not any(has_permission(c,user['id'],wid,p) for p in ('roles.draft','roles.publish','role.assign')):
            error('Insufficient permission',403)
        roles=rows(c,'SELECT * FROM custom_roles WHERE workspace_id=? ORDER BY name',(wid,))
        for r in roles:r['permissions']=json.loads(r['permissions'])
        return {'roles':roles,'permissions':sorted(CUSTOM_PERMISSIONS),
                'drafts':rows(c,'SELECT * FROM role_drafts WHERE workspace_id=? ORDER BY created_at DESC',(wid,))}


@app.post('/api/workspaces/{wid}/roles/drafts')
async def create_role_draft(wid:str,req:Request):
    d=await body(req)
    name=clean_string(d.get('name',''),'Role name')
    perms=d.get('permissions',[])
    if not isinstance(perms,list) or not all(isinstance(p,str) for p in perms) or not set(perms)<=CUSTOM_PERMISSIONS:
        error('One or more permissions are not available for custom roles')
    role_id=d.get('role_id')
    with db() as c:
        user=require_workspace(req,c,wid,'roles.draft')
        if role_id and not one(c,'SELECT id FROM custom_roles WHERE id=? AND workspace_id=?',(role_id,wid)):
            error('Role not found',404)
        did=uid()
        c.execute('INSERT INTO role_drafts VALUES (?,?,?,?,?,?,?,?,?)',
                  (did,wid,role_id,name,json.dumps(sorted(set(perms))),user['id'],'pending',None,now()))
        audit(c,wid,user['id'],'role.drafted',{'draft_id':did,'name':name,'permissions':perms})
        return {'id':did}


@app.post('/api/role-drafts/{did}/publish')
def publish_role(did:str,req:Request):
    with db() as c:
        d=one(c,'SELECT * FROM role_drafts WHERE id=?',(did,))
        if not d or d['status']!='pending':error('Draft not pending',404)
        user=require_workspace(req,c,d['workspace_id'],'roles.publish')
        is_self_approval = user['id'] == d['created_by']
        superadmin_override = is_self_approval and is_platform_superadmin(c, user['id'])
        if is_self_approval and not superadmin_override:
            error('Draft author cannot approve their own change',403)
        if d['role_id']:
            current=one(c,'SELECT version FROM custom_roles WHERE id=?',(d['role_id'],))
            if not current:error('Role not found',404)
            rid=d['role_id'];v=current['version']+1
            c.execute('UPDATE custom_roles SET name=?,version=?,permissions=? WHERE id=?',
                      (d['name'],v,d['permissions'],rid))
        else:
            rid=uid();v=1
            c.execute('INSERT INTO custom_roles VALUES (?,?,?,?,?,?)',
                      (rid,d['workspace_id'],d['name'],v,d['permissions'],now()))
        c.execute('INSERT INTO role_versions VALUES (?,?,?,?,?,?)',(uid(),rid,v,d['permissions'],user['id'],now()))
        c.execute('UPDATE role_drafts SET status=?,reviewed_by=? WHERE id=?',('published',user['id'],did))
        audit(c,d['workspace_id'],user['id'],'role.published',{'role_id':rid,'version':v,'draft_id':did,
                                                                   'self_approved':is_self_approval,
                                                                   'superadmin_override':superadmin_override})
        return {'role_id':rid,'version':v}


@app.post('/api/workspaces/{wid}/roles/assign')
async def assign_role(wid:str,req:Request):
    d=await body(req)
    with db() as c:
        user=require_workspace(req,c,wid,'role.assign')
        role=one(c,'SELECT * FROM custom_roles WHERE id=? AND workspace_id=?',(d.get('role_id'),wid))
        if not role:error('Unknown role')
        target=d.get('user_id')
        if not membership(c,target,wid):error('Target must belong to this workspace')
        cid=d.get('class_id') or ''
        if cid and not one(c,'SELECT id FROM classes WHERE id=? AND workspace_id=?',(cid,wid)):
            error('Class not found')
        superadmin_override = target == user['id'] and is_platform_superadmin(c,user['id'])
        if target==user['id'] and not superadmin_override:
            error('Self-assignment of custom permissions is prohibited',403)
        for permission in json.loads(role['permissions']):
            if not has_permission(c,user['id'],wid,permission,cid or None):
                error(f'Cannot delegate permission you do not hold: {permission}',403)
        c.execute('INSERT OR IGNORE INTO custom_role_assignments VALUES (?,?,?,?)',(wid,target,role['id'],cid))
        audit(c,wid,user['id'],'role.assigned',{'role_id':role['id'],'user_id':target,'class_id':cid,
                                                'superadmin_override':superadmin_override})
        return {'ok':True}


@app.get('/api/workspaces/{wid}/audit')
def audit_list(wid:str,req:Request):
    with db() as c:
        require_workspace(req,c,wid,'workspace.manage')
        return rows(c,f'''SELECT a.id,a.event,a.payload,a.created_at,u.name actor FROM audits a
                         LEFT JOIN users u ON u.id=a.actor_id WHERE a.workspace_id=?
                         ORDER BY a.{AUDIT_ORDER} DESC LIMIT 100''',(wid,))


@app.post('/api/workspaces/{wid}/settings')
async def settings(wid:str,req:Request):
    d=await body(req)
    try:
        grace=int(d.get('grace_hours'))
        recon=int(d.get('reconciliation_hours'))
    except (ValueError,TypeError):error('Invalid hours')
    if not 1<=grace<=72 or not 1<=recon<=168:
        error('Grace period must be 1–72 hours; reconciliation period 1–168 hours')
    tz=clean_string(d.get('timezone',''),'Time zone',100)
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz)
    except Exception:error('Unrecognised IANA time zone')
    with db() as c:
        user=require_workspace(req,c,wid,'workspace.manage')
        c.execute('UPDATE workspaces SET grace_hours=?,reconciliation_hours=?,timezone=? WHERE id=?',
                  (grace,recon,tz,wid))
        audit(c,wid,user['id'],'workspace.settings.updated',{'grace_hours':grace,'reconciliation_hours':recon,'timezone':tz})
        return {'ok':True}



# --- Teacher-only, camera-selfie check-in (v3) ---
def require_selfie_feature():
    if not SELFIE_CHECKIN_ENABLED:
        error('Selfie check-in is disabled until your institution authorises its use.',503)


def throttle_public(req: Request, action: str, max_count: int=50, window: int=60):
    # In-memory fast-path; server-side ticket, roster and unique constraints are durable.
    ip=req.client.host if req.client else 'unknown'
    key=f'{action}:{ip}'
    stamp=time.monotonic()
    previous=[x for x in PUBLIC_LIMITS.get(key,[]) if stamp-x<window]
    if len(previous)>=max_count:
        error('Too many requests. Try again shortly.',429)
    previous.append(stamp)
    PUBLIC_LIMITS[key]=previous
    if len(PUBLIC_LIMITS)>15000:
        PUBLIC_LIMITS.clear()


def qr_slot():
    return int(time.time())//QR_ROTATION_SECONDS


def rotating_qr_token(sid:str):
    slot=qr_slot()
    msg=f'AE3:{sid}:{slot}'
    sig=hmac.new(APP_SECRET,('student-qr|'+msg).encode(),hashlib.sha256).hexdigest()
    return f'{msg}:{sig}'


def require_rotating_qr(c,token:str):
    parts=token.split(':') if isinstance(token,str) else []
    if len(parts)!=4 or parts[0]!='AE3' or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',parts[1]):
        error('QR code is invalid or has expired. Scan the current classroom QR.',400)
    try: slot=int(parts[2])
    except (ValueError,TypeError): error('Invalid QR code',400)
    if slot not in (qr_slot(),qr_slot()-1):
        error('QR code expired. Scan the current code displayed by your teacher.',410)
    msg=':'.join(parts[:3])
    correct=hmac.new(APP_SECRET,('student-qr|'+msg).encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(correct,parts[3]):
        error('QR code signature invalid',403)
    sid=parts[1]
    s=one(c,'SELECT * FROM class_sessions WHERE id=?',(sid,))
    if not s or s['state'] not in ('open','scheduled'): error('Classroom check-in is not open',410)
    now_utc=datetime.now(timezone.utc)
    if now_utc<parse_time(s['starts_at']) or now_utc>parse_time(s['ends_at']):
        error('Classroom check-in is outside the permitted time window',410)
    check_workspace_writable(c,s['workspace_id'])
    return s


def require_ticket(c,token:str):
    parts=token.split(':') if isinstance(token,str) else []
    if len(parts)!=4 or parts[0]!='AE-T3' or not re.fullmatch(r'[a-f0-9]{32}',parts[1]):
        error('Session expired. Scan the classroom QR again.',410)
    try: epoch=int(parts[2])
    except (ValueError,TypeError): error('Invalid check-in ticket',400)
    signed=':'.join(parts[:3])
    digest=hmac.new(APP_SECRET,('student-ticket|'+signed).encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(digest,parts[3]) or epoch<int(time.time()):
        error('Session expired. Scan the classroom QR again.',410)
    ticket=one(c,'SELECT * FROM checkin_tickets WHERE id=?',(parts[1],))
    if not ticket or ticket['used_at'] or parse_time(ticket['expires_at'])<datetime.now(timezone.utc):
        error('This check-in link has expired or was already used.',410)
    session=one(c,'SELECT state,ends_at FROM class_sessions WHERE id=?',(ticket['session_id'],))
    if not session or session['state'] not in ('open','scheduled') or datetime.now(timezone.utc)>parse_time(session['ends_at']):
        error('Attendance was stopped by the teacher or the session has ended.',410)
    return ticket


def encrypt_selfie(photo:bytes,sid:str,checkin_id:str)->str:
    key=hashlib.sha256(APP_SECRET+b'|AttendEase-selfie-AESGCM-v1').digest()
    nonce=os.urandom(12)
    ciphertext=AESGCM(key).encrypt(nonce,photo,(sid+':'+checkin_id).encode())
    return base64.b64encode(nonce+ciphertext).decode('ascii')


def decrypt_selfie(blob:str,sid:str,checkin_id:str)->bytes:
    combined=base64.b64decode(blob,validate=True)
    key=hashlib.sha256(APP_SECRET+b'|AttendEase-selfie-AESGCM-v1').digest()
    return AESGCM(key).decrypt(combined[:12],combined[12:],(sid+':'+checkin_id).encode())


def require_one_visible_face(jpeg: bytes) -> None:
    """Screen selfies for multiple people; detection is not identity verification.

    A conservative server-side gate: never convert detection failures into an
    accepted check-in. Teachers can mark attendance manually when detection fails.
    """
    try:
        import cv2
        import numpy as np
        picture = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if picture is None:
            error('Could not read the selfie. Please retake it.', 400)
        gray = cv2.equalizeHist(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY))
        height, width = gray.shape
        cascade_folder = cv2.data.haarcascades
        filenames = ('haarcascade_frontalface_default.xml', 'haarcascade_profileface.xml')
        models = [cv2.CascadeClassifier(cascade_folder + name) for name in filenames]
        if any(model.empty() for model in models):
            raise RuntimeError('OpenCV face-detection model unavailable')
        candidates = []
        for index, model in enumerate(models):
            # Check both profile orientations; merge overlapping detections below.
            for flipped in ([False] if index == 0 else [False, True]):
                scan = cv2.flip(gray, 1) if flipped else gray
                boxes = model.detectMultiScale(
                    scan, scaleFactor=1.08, minNeighbors=4,
                    minSize=(max(24, width // 18), max(24, height // 18)),
                )
                for x, y, w, h in boxes:
                    if flipped:
                        x = width - (x + w)
                    candidates.append((int(x), int(y), int(w), int(h)))
        faces = []
        for candidate in sorted(candidates, key=lambda box: box[2] * box[3], reverse=True):
            x, y, w, h = candidate
            duplicate = False
            for fx, fy, fw, fh in faces:
                overlap = max(0, min(x + w, fx + fw) - max(x, fx)) * max(
                    0, min(y + h, fy + fh) - max(y, fy))
                if overlap / max(1, min(w * h, fw * fh)) > 0.30:
                    duplicate = True
                    break
            if not duplicate:
                faces.append(candidate)
            if len(faces) > 1:
                error('More than one face detected. Take a selfie alone, with nobody else in the frame.', 400)
        if len(faces) != 1:
            error('No clear single face detected. Face the camera in good lighting or ask your teacher to mark attendance manually.', 400)
    except HTTPException:
        raise
    except Exception:
        logging.exception('selfie_face_detection_failed')
        error('Selfie face verification is temporarily unavailable. Ask your teacher for manual attendance.', 503)


def normalise_selfie(value)->bytes:
    if not isinstance(value,str) or not value.startswith('data:image/jpeg;base64,') or len(value)>275000:
        error('Take a new camera selfie. JPEG photos must be under 200 KB.',400)
    try:
        image_bytes=base64.b64decode(value.split(',',1)[1],validate=True)
        if len(image_bytes)>200000: error('Selfie is too large',413)
        image=Image.open(io.BytesIO(image_bytes))
        if image.format != 'JPEG': error('Only camera JPEG photos are accepted',400)
        if image.width<140 or image.height<140 or image.width*image.height>5_000_000:
            error('Invalid selfie dimensions',400)
        image.load()
        image=ImageOps.exif_transpose(image).convert('RGB')
        image.thumbnail((640,640))
        output=io.BytesIO()
        image.save(output,format='JPEG',quality=74,optimize=True)
        data=output.getvalue()
        if len(data)>180000: error('Selfie is too large',413)
        require_one_visible_face(data)
        return data
    except (UnidentifiedImageError, OSError, ValueError, binascii.Error):
        error('The camera image could not be decoded. Retake your selfie.',400)


def erase_expired_photos(c):
    # Remove expired dependent email challenges before deleting their parent tickets.
    # Keep attendance and selfie metadata intact; redact only expired photo data.
    cutoff=now()
    c.execute("UPDATE selfie_checkins SET photo_cipher='' WHERE photo_cipher<>'' AND expires_at<?",(cutoff,))
    c.execute('DELETE FROM checkin_email_challenges WHERE ticket_id IN (SELECT id FROM checkin_tickets WHERE expires_at<?)',(cutoff,))
    c.execute('DELETE FROM checkin_tickets WHERE expires_at<?',(cutoff,))


@app.get('/api/sessions/{sid}/projector-status')
def projector_status(sid:str,req:Request):
    with db() as c:
        user,s=require_session(req,c,sid,'class.view')
        total=one(c,'SELECT COUNT(*) n FROM enrolments WHERE class_id=?',(s['class_id'],))['n']
        summary=rows(c,'SELECT status,COUNT(*) n FROM selfie_checkins WHERE session_id=? GROUP BY status',(sid,))
        groups={r['status']:r['n'] for r in summary}
        stamp=datetime.now(timezone.utc)
        qr_available=(s['state'] in ('open','scheduled') and
                      parse_time(s['starts_at'])<=stamp<=parse_time(s['ends_at']))
        # Teachers may preview the rotating QR, but a preview never enables student data collection.
        accepting_checkins=SELFIE_CHECKIN_ENABLED and EMAIL_ENABLED
        return {'title':s['title'],'starts_at':s['starts_at'],'ends_at':s['ends_at'],
                'total':total,'checked_in':groups.get('provisional',0)+groups.get('confirmed',0),
                'flagged':groups.get('flagged',0),'closed':not qr_available,
                'qr_available':qr_available,'preview_only':not accepting_checkins,
                'enabled':accepting_checkins,
                'email_configured':EMAIL_ENABLED,
                'student_checkin_enabled':SELFIE_CHECKIN_ENABLED}


@app.get('/projector/{sid}')
def projector_page(sid:str,req:Request):
    with db() as c:
        require_session(req,c,sid,'class.view')
    return FileResponse(WEB/'projector.html',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})


@app.get('/api/sessions/{sid}/student-qr.png')
def student_qr_image(sid:str,req:Request):
    # Display is independently available to authorised teachers; public check-in stays gated.
    with db() as c:
        _,s=require_session(req,c,sid,'class.view')
        if s['state'] not in ('open','scheduled') or not (parse_time(s['starts_at'])<=datetime.now(timezone.utc)<=parse_time(s['ends_at'])):
            error('Open the session during the scheduled class to display a student QR',409)
        check_workspace_writable(c,s['workspace_id'])
        token=rotating_qr_token(sid)
    link=f'{str(req.base_url).rstrip("/")}/checkin?t={quote(token)}'
    qr=qrcode.QRCode(box_size=7,border=2,error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(link);qr.make(fit=True)
    out=io.BytesIO()
    qr.make_image(fill_color='#14293b',back_color='white').save(out,format='PNG')
    return Response(out.getvalue(),media_type='image/png',headers={'Cache-Control':'no-store, private', 'Pragma':'no-cache'})


@app.get('/api/public/checkin/start')
def start_public_checkin(req:Request,t:str=''):
    # Preview the QR and class without collecting real student data.
    # Ticket issuance, OTP email, selfie upload and attendance remain disabled.
    throttle_public(req,'start',600)
    with db() as c:
        s=require_rotating_qr(c,t)
        if not (SELFIE_CHECKIN_ENABLED and (EMAIL_ENABLED or not STUDENT_EMAIL_OTP_REQUIRED)):
            return {'preview_only':True,'session_title':s['title'],
                    'message':'QR preview only. Student email verification and selfie attendance are not available for this session. No attendance was recorded. Ask your teacher to mark attendance manually.'}
        ticket_id=uid()
        expire=min(int(time.time())+720,int(parse_time(s['ends_at']).timestamp()))
        until=datetime.fromtimestamp(expire,timezone.utc).isoformat(timespec='seconds')
        erase_expired_photos(c)
        c.execute('INSERT INTO checkin_tickets VALUES (?,?,?,NULL)',(ticket_id,s['id'],until))
        text=f'AE-T3:{ticket_id}:{expire}'
        tag=hmac.new(APP_SECRET,('student-ticket|'+text).encode(),hashlib.sha256).hexdigest()
        return {'ticket':f'{text}:{tag}','session_title':s['title'],
                'expires_in_seconds':max(1,expire-int(time.time())),'photo_required':True,'otp_required':STUDENT_EMAIL_OTP_REQUIRED,
                'notice':'Selfie is reviewed only by authorised staff and removed after the retention period. A selfie is not proof of physical presence. Ask your teacher for a manual alternative.'}


@app.post('/api/public/checkin/request-code')
async def request_student_checkin_code(req:Request):
    require_selfie_feature()
    if not EMAIL_ENABLED:
        error('Email verification is not configured. Ask your teacher for manual attendance.',503)
    throttle_public(req,'checkin-otp-request',300,3600)
    d=await body(req)
    email=str(d.get('email','')).strip().lower()
    if len(email)>254 or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email):
        error('Enter your registered email address',400)
    ticket_str=d.get('ticket','')
    # Never disclose whether an email is on the teacher's roster.
    generic={'ok':True,'message':'If this email is registered for this class, a verification code was sent.'}
    with db() as c:
        ticket=require_ticket(c,ticket_str)
        sess=one(c,'SELECT * FROM class_sessions WHERE id=?',(ticket['session_id'],))
        if not sess or datetime.now(timezone.utc)>parse_time(sess['ends_at']):
            error('Attendance has ended',410)
        learner=one(c,'''SELECT l.id,le.email FROM learners l
                         JOIN enrolments e ON e.learner_id=l.id
                         JOIN learner_emails le ON le.learner_id=l.id
                         WHERE e.class_id=? AND LOWER(le.email)=?''',(sess['class_id'],email))
        if not learner or not learner['email']:
            return generic
        prior=one(c,'SELECT COUNT(*) n FROM checkin_email_challenges WHERE session_id=? AND learner_id=? AND created_at>?',
                  (sess['id'],learner['id'],(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(timespec='seconds')))
        if prior and prior['n']>=3:
            error('Too many verification requests. Ask your teacher for assistance.',429)
        if one(c,'SELECT id FROM selfie_checkins WHERE session_id=? AND learner_id=?',(sess['id'],learner['id'])):
            error('Attendance was already submitted. Ask your teacher for assistance.',409)
        code=f'{secrets.randbelow(1000000):06d}'
        code_hash=email_digest('class_checkin:'+ticket['id'],learner['email'],code)
        expires=min(datetime.now(timezone.utc)+timedelta(minutes=5),parse_time(ticket['expires_at']))
        c.execute('DELETE FROM checkin_email_challenges WHERE ticket_id=?',(ticket['id'],))
        c.execute('INSERT INTO checkin_email_challenges VALUES (?,?,?,?,?,?,0,NULL,?)',
                  (ticket['id'],sess['id'],learner['id'],learner['email'],code_hash,
                   expires.isoformat(timespec='seconds'),now()))
    try:
        await asyncio.to_thread(deliver_email_sync,learner['email'],'Your AttendEase classroom code',
                                f'Your classroom verification code is {code}. It expires in 5 minutes. Never share it.')
    except Exception:
        with db() as c:
            c.execute('DELETE FROM checkin_email_challenges WHERE ticket_id=?',(ticket['id'],))
        error('Unable to deliver the verification email. Ask your teacher for help.',503)
    return generic


@app.post('/api/public/checkin/verify-code')
async def verify_student_checkin_code(req:Request):
    require_selfie_feature()
    throttle_public(req,'checkin-otp-verify',1200,3600)
    d=await body(req)
    code=str(d.get('code','')).strip()
    if not re.fullmatch(r'\d{6}',code): error('Enter your six-digit verification code',400)
    with db() as c:
        ticket=require_ticket(c,d.get('ticket',''))
        ch=one(c,'SELECT * FROM checkin_email_challenges WHERE ticket_id=?',(ticket['id'],))
        if not ch or ch['verified_at'] or ch['attempts']>=5 or parse_time(ch['expires_at'])<=datetime.now(timezone.utc):
            error('Code expired or unavailable. Scan the classroom QR again.',401)
        # Teacher reassignment of a roster email revokes any old OTP, even if an
        # outstanding challenge was issued just before the address changed.
        currently_allowed=one(c,'''SELECT l.id FROM learners l
                                   JOIN enrolments e ON e.learner_id=l.id
                                   JOIN learner_emails le ON le.learner_id=l.id
                                   JOIN class_sessions s ON s.class_id=e.class_id
                                   WHERE s.id=? AND l.id=? AND LOWER(le.email)=?''',
                              (ticket['session_id'],ch['learner_id'],ch['recipient'].lower()))
        if not currently_allowed:
            error('Code expired or unavailable. Scan the classroom QR again.',401)
        c.execute('UPDATE checkin_email_challenges SET attempts=attempts+1 WHERE ticket_id=?',(ticket['id'],))
        if not hmac.compare_digest(ch['code_hash'],email_digest('class_checkin:'+ticket['id'],ch['recipient'],code)):
            error('Incorrect verification code',401)
        c.execute('UPDATE checkin_email_challenges SET verified_at=? WHERE ticket_id=?',(now(),ticket['id']))
    return {'ok':True,'message':'Email verified. You can now take your selfie.'}


@app.post('/api/public/checkin')
async def submit_selfie_checkin(req:Request):
    require_selfie_feature()
    throttle_public(req,'submit',300)
    if int(req.headers.get('content-length','0') or '0')>295000:
        error('Upload too large',413)
    d=await body(req)
    if d.get('consent') is not True:
        error('Please confirm the photo collection notice or request teacher-assisted attendance',400)
    # Student identity is derived from the verified roster-bound email challenge.
    # Student ID remains supported for synthetic, OTP-disabled test fixtures only.
    student_id=(str(d.get('student_id') or '').strip().upper() if not STUDENT_EMAIL_OTP_REQUIRED else '')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        try:
            ticket=require_ticket(c,d.get('ticket',''))
            if STUDENT_EMAIL_OTP_REQUIRED:
                challenge=one(c,'SELECT * FROM checkin_email_challenges WHERE ticket_id=?',(ticket['id'],))
                if not challenge or not challenge['verified_at'] or parse_time(challenge['expires_at'])<=datetime.now(timezone.utc):
                    error('Verify the one-time code sent to your registered email before taking a selfie',403)
            sess=one(c,'SELECT * FROM class_sessions WHERE id=?',(ticket['session_id'],))
            if not sess or sess['state'] not in ('open','scheduled') or datetime.now(timezone.utc)>parse_time(sess['ends_at']):
                error('The classroom session has ended',410)
            check_workspace_writable(c,sess['workspace_id'])
            if STUDENT_EMAIL_OTP_REQUIRED:
                learner=one(c,'''SELECT l.id FROM learners l
                                 JOIN enrolments e ON e.learner_id=l.id
                                 JOIN learner_emails le ON le.learner_id=l.id
                                 WHERE e.class_id=? AND l.id=? AND LOWER(le.email)=?''',
                            (sess['class_id'],challenge['learner_id'],challenge['recipient'].lower()))
                if not learner: error('Registered email no longer belongs to this class. Ask your teacher for help.',403)
                learner_id=learner['id']
            else:
                # Legacy synthetic tests run with OTP verification disabled.
                matched=rows(c,"""SELECT l.id FROM learners l JOIN enrolments e ON e.learner_id=l.id
                               WHERE e.class_id=? AND UPPER(l.student_code)=?""",(sess['class_id'],student_id))
                if len(matched)!=1: error('Student not found on this class roster',403)
                learner_id=matched[0]['id']
            jpeg=normalise_selfie(d.get('image',''))
            old=one(c,'SELECT status,finalised,source FROM attendance WHERE session_id=? AND learner_id=?',
                    (sess['id'],learner_id))
            existing=one(c,'SELECT id FROM selfie_checkins WHERE session_id=? AND learner_id=?',(sess['id'],learner_id))
            if existing: error('A selfie check-in was already submitted for this session. Ask your teacher to review it.',409)
            if old and old['finalised']: error('Attendance has already been finalised for this student. Contact your teacher.',409)
            flagged=bool(old and old['status']!='unconfirmed')
            submission_id=uid()
            created=now()
            expires=(datetime.now(timezone.utc)+timedelta(hours=SELFIE_RETENTION_HOURS)).isoformat(timespec='seconds')
            status='flagged' if flagged else 'provisional'
            c.execute("""INSERT INTO selfie_checkins
                         (id,session_id,learner_id,status,photo_cipher,created_at,expires_at,reviewed_by,reviewed_at,review_note)
                         VALUES (?,?,?,?,?,?,?,NULL,NULL,NULL)""",
                      (submission_id,sess['id'],learner_id,status,encrypt_selfie(jpeg,sess['id'],submission_id),created,expires))
            if not old:
                c.execute('INSERT INTO attendance VALUES (?,?,?,?,?,?,?)',
                          (sess['id'],learner_id,'unconfirmed','selfie_'+status,0,None,created))
            consumed=c.execute('UPDATE checkin_tickets SET used_at=? WHERE id=? AND used_at IS NULL RETURNING id',
                               (created,ticket['id'])).fetchone()
            if not consumed: error('This check-in link was already used',410)
            audit(c,sess['workspace_id'],None,'checkin.selfie_submitted',
                  {'session_id':sess['id'],'learner_id':learner_id,'checkin_id':submission_id,'status':status,'photo_retention_hours':SELFIE_RETENTION_HOURS})
            erase_expired_photos(c)
            c.execute('COMMIT')
            return {'ok':True,'status':status,'message':'Submission received. Attendance is provisional until your teacher finalises it.'}
        except Exception:
            c.execute('ROLLBACK')
            raise


@app.get('/api/sessions/{sid}/selfie-checkins')
def get_selfie_queue(sid:str,req:Request):
    with db() as c:
        user,s=require_session(req,c,sid,'attendance.manual')
        erase_expired_photos(c)
        items=rows(c,"""SELECT sc.id,sc.learner_id,l.name,l.student_code,sc.status,
                        sc.created_at,sc.expires_at,sc.reviewed_at,sc.review_note,
                        CASE WHEN sc.photo_cipher='' THEN 0 ELSE 1 END photo_available
                        FROM selfie_checkins sc JOIN learners l ON l.id=sc.learner_id
                        WHERE sc.session_id=? ORDER BY sc.created_at DESC""",(sid,))
        return {'items':items,'provisional':sum(x['status']=='provisional' for x in items),
                'flagged':sum(x['status']=='flagged' for x in items)}


@app.get('/api/selfie-checkins/{checkin_id}/photo')
def private_selfie_photo(checkin_id:str,req:Request):
    with db() as c:
        row=one(c,'SELECT * FROM selfie_checkins WHERE id=?',(checkin_id,))
        if not row: error('Photo not found',404)
        _,s=require_session(req,c,row['session_id'],'attendance.manual')
        erase_expired_photos(c)
        if row['expires_at']<now() or not row['photo_cipher']:
            error('Photo was deleted under the retention policy',410)
        raw=decrypt_selfie(row['photo_cipher'],row['session_id'],row['id'])
        return Response(raw,media_type='image/jpeg',headers={'Cache-Control':'no-store, private','Content-Disposition':'inline; filename="classroom-selfie.jpg"'})


@app.post('/api/selfie-checkins/{checkin_id}/review')
async def review_selfie_checkin(checkin_id:str,req:Request):
    d=await body(req)
    decision=d.get('decision')
    if decision not in ('confirm','flag','reject'): error('Invalid review decision',400)
    note=clean_string(d.get('reason','Teacher review'),'Decision reason',400)
    with db() as c:
        row=one(c,'SELECT * FROM selfie_checkins WHERE id=?',(checkin_id,))
        if not row: error('Submission not found',404)
        user,s=require_session(req,c,row['session_id'],'attendance.manual')
        check_workspace_writable(c,s['workspace_id'])
        if row['status'] in ('confirmed','rejected'):
            error('This submission was already reviewed',409)
        old=one(c,'SELECT finalised FROM attendance WHERE session_id=? AND learner_id=?',
                (s['id'],row['learner_id']))
        if old and old['finalised']: error('Attendance already finalised; use the correction workflow',409)
        next_status={'confirm':'confirmed','flag':'flagged','reject':'rejected'}[decision]
        c.execute('UPDATE selfie_checkins SET status=?,reviewed_by=?,reviewed_at=?,review_note=? WHERE id=?',
                  (next_status,user['id'],now(),note,checkin_id))
        if decision=='confirm':
            c.execute("""UPDATE attendance SET status='present',source='teacher_selfie_review',
                         decided_by=?,updated_at=? WHERE session_id=? AND learner_id=? AND finalised=0""",
                      (user['id'],now(),s['id'],row['learner_id']))
        elif decision=='reject':
            c.execute("""UPDATE attendance SET status='unconfirmed',source='selfie_rejected',
                         decided_by=?,updated_at=? WHERE session_id=? AND learner_id=? AND finalised=0""",
                      (user['id'],now(),s['id'],row['learner_id']))
        audit(c,s['workspace_id'],user['id'],'checkin.selfie_reviewed',
              {'checkin_id':checkin_id,'decision':decision,'reason':note,
               'superadmin_approval':is_platform_superadmin(c,user['id'])})
        return {'ok':True,'status':next_status}


@app.post('/api/sessions/{sid}/selfie-finalize')
def finalize_provisional_selfies(sid:str,req:Request):
    with db() as c:
        user,s=require_session(req,c,sid,'attendance.reconcile')
        check_workspace_writable(c,s['workspace_id'])
        if parse_time(s['ends_at'])>datetime.now(timezone.utc):
            error('You can finalise provisional selfies after the session has ended',409)
        # Only unflagged, submitted records; never silently confirm flagged or rejected entries.
        todo=rows(c,"""SELECT sc.id,sc.learner_id FROM selfie_checkins sc
                       JOIN attendance a ON a.session_id=sc.session_id AND a.learner_id=sc.learner_id
                       WHERE sc.session_id=? AND sc.status='provisional'
                       AND a.status='unconfirmed' AND a.finalised=0""",(sid,))
        if not todo: return {'ok':True,'confirmed':0}
        for entry in todo:
            c.execute("""UPDATE attendance SET status='present',source='selfie_batch_review',
                         finalised=1,decided_by=?,updated_at=? WHERE session_id=? AND learner_id=? AND finalised=0""",
                      (user['id'],now(),sid,entry['learner_id']))
            c.execute('UPDATE selfie_checkins SET status=?,reviewed_by=?,reviewed_at=?,review_note=? WHERE id=?',
                      ('confirmed',user['id'],now(),'Teacher batch finalisation of valid provisional submissions',entry['id']))
        audit(c,s['workspace_id'],user['id'],'checkin.selfie_batch_finalized',
              {'session_id':sid,'count':len(todo),'basis':'valid_submission_not_presence_proof',
               'superadmin_approval':is_platform_superadmin(c,user['id'])})
        return {'ok':True,'confirmed':len(todo)}

@app.get('/checkin')
def student_checkin_page():
    return FileResponse(WEB/'checkin.html',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})


@app.post('/api/attendance/{sid}/{learner_id}/amend')
async def amend_finalized_attendance(sid:str,learner_id:str,req:Request):
    d=await body(req)
    status=d.get('status')
    if status not in ('present','absent','late','excused'): error('Invalid attendance status',400)
    reason=clean_string(d.get('reason',''),'Correction reason',400)
    if len(reason)<8: error('A reason of at least eight characters is required',400)
    with db() as c:
        s=one(c,'SELECT * FROM class_sessions WHERE id=?',(sid,))
        if not s: error('Session not found',404)
        user=require_workspace(req,c,s['workspace_id'],'workspace.manage')
        check_workspace_writable(c,s['workspace_id'])
        if not one(c,'SELECT learner_id FROM enrolments WHERE class_id=? AND learner_id=?',(s['class_id'],learner_id)):
            error('Student is not enrolled in this class',404)
        existing=one(c,'SELECT * FROM attendance WHERE session_id=? AND learner_id=?',(sid,learner_id))
        if not existing or not existing['finalised']: error('Only finalised records can be amended here',409)
        c.execute("""UPDATE attendance SET status=?,source='admin_amendment',finalised=1,
                     decided_by=?,updated_at=? WHERE session_id=? AND learner_id=?""",
                  (status,user['id'],now(),sid,learner_id))
        audit(c,s['workspace_id'],user['id'],'attendance.amended',
              {'session_id':sid,'learner_id':learner_id,'previous':existing['status'],
               'new':status,'reason':reason,'prior_source':existing['source'],
               'superadmin_approval':is_platform_superadmin(c,user['id'])})
        return {'ok':True,'status':status}


@app.get('/manifest.json')
def manifest():
    return FileResponse(WEB/'manifest.json',media_type='application/manifest+json')


@app.get('/sw.js')
def sw():
    return FileResponse(WEB/'sw.js',media_type='application/javascript',headers={'Service-Worker-Allowed':'/'})


@app.get('/icon.svg')
def icon():
    return FileResponse(WEB/'icon.svg',media_type='image/svg+xml')


@app.get('/')
def index():
    return FileResponse(WEB/'index.html',headers={'Cache-Control':'no-cache'})
