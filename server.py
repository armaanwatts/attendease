"""AttendEase 2.0 community prototype: multi-tenant attendance application.

Local-first demonstration, not a certified academic records system. See docs/SECURITY.md.
"""
from __future__ import annotations

import csv
import asyncio
import html
import urllib.request
import urllib.error
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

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
BOOTSTRAP_EMAIL = os.environ.get('ATTENDEASE_BOOTSTRAP_EMAIL', '').strip().lower()
BOOTSTRAP_CODE_HASH = os.environ.get('ATTENDEASE_BOOTSTRAP_CODE_SHA256', '').lower()
BOOTSTRAP_FAILURES = []
BOOTSTRAP_EXPIRY = time.time() + 2 * 3600
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '').strip()
EMAIL_FROM = os.environ.get('ATTENDEASE_FROM_EMAIL', '').strip()
EMAIL_ENABLED = bool(RESEND_API_KEY and EMAIL_FROM and '@' in EMAIL_FROM)
EMAIL_FAILURES: dict[str, list[float]] = {}
PRODUCTION = os.environ.get('ATTENDEASE_PRODUCTION', '0') == '1'
if PRODUCTION:
    if DEMO_SEED or PUBLIC_DEMO:
        raise RuntimeError('Production must not enable shared demo accounts or public demo mode.')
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


def deliver_email_sync(recipient: str, subject: str, message: str) -> None:
    """Resend HTTPS API; never log credentials or one-time codes."""
    if not EMAIL_ENABLED:
        error('Email delivery is not configured', 503)
    payload = json.dumps({
        'from': EMAIL_FROM,
        'to': [recipient],
        'subject': subject,
        'html': '<div style="font-family:system-ui,sans-serif;max-width:540px;margin:auto;padding:32px">'
                '<h2 style="color:#102a43">AttendEase</h2><p>' + html.escape(message).replace('\n', '<br>') + '</p>'
                '<p style="color:#5f6c76;font-size:12px">If you did not request this, ignore this message.</p></div>',
    }).encode()
    request = urllib.request.Request(
        'https://api.resend.com/emails', data=payload,
        headers={'Authorization': 'Bearer ' + RESEND_API_KEY, 'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            if response.status not in (200, 201, 202):
                raise RuntimeError('Email service returned an unexpected status')
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
        # Avoid including exception body/headers in logs: provider errors may contain metadata.
        raise RuntimeError('Unable to send email through the configured provider') from None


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
            CREATE TABLE IF NOT EXISTS classes (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                title TEXT NOT NULL, code TEXT NOT NULL, teacher_id TEXT REFERENCES users(id),
                created_at TEXT NOT NULL, UNIQUE(workspace_id,code)
            );
            CREATE TABLE IF NOT EXISTS learners (
                id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                name TEXT NOT NULL, student_code TEXT NOT NULL,
                linked_user_id TEXT REFERENCES users(id), created_at TEXT NOT NULL,
                UNIQUE(workspace_id,student_code)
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
    """One-time owner pilot activation; not external institutional verification."""
    wid = os.environ.get('ATTENDEASE_PILOT_WORKSPACE_ID', '').strip()
    if not wid:
        return
    with db() as c:
        w = one(c, """SELECT w.id,w.status,w.kind,w.name,w.owner_id,u.email
                      FROM workspaces w JOIN users u ON u.id=w.owner_id
                      WHERE w.id=?""", (wid,))
        if not w or w['status'] != 'demo':
            return
        owner = one(c, """SELECT user_id FROM platform_admins
                          WHERE user_id=? AND role='superadmin'""", (w['owner_id'],))
        if not (w['kind'] == 'university'
                and w['name'] == 'University of York Mumbai HCI Classes'
                and w['email'].lower() == BOOTSTRAP_EMAIL
                and owner):
            raise RuntimeError('Pilot activation rejected: expected workspace owner/superadmin identity does not match')
        c.execute('BEGIN IMMEDIATE')
        try:
            current = one(c, 'SELECT status FROM workspaces WHERE id=?', (wid,))
            if current and current['status'] == 'demo':
                c.execute("UPDATE workspaces SET status='pilot' WHERE id=? AND status='demo'", (wid,))
                audit(c, wid, w['owner_id'], 'workspace.pilot_activated',
                      {'mode':'scoped_founder_pilot','institution_independently_verified':False,
                       'note':'University authorisation and production security review still required'})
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
    return user


def membership(c, uid_, wid):
    return one(c, 'SELECT * FROM memberships WHERE workspace_id=? AND user_id=? AND active=1',(wid,uid_))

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
    return user,sess


def check_workspace_writable(c,wid):
    ws=one(c,'SELECT * FROM workspaces WHERE id=?',(wid,))
    if not ws:
        error('Workspace not found',404)
    if ws['status']=='demo':
        error('This provisional institution is demo-only; pilot activation or institution verification is required',403)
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
    return {'ok':True,'service':'AttendEase 2.0','public_demo':PUBLIC_DEMO,'signups_enabled':SIGNUPS_ENABLED,'utc':now()}


@app.get('/api/setup/status')
def setup_status():
    with db() as c:
        return {'required': not bool(one(c, 'SELECT id FROM users LIMIT 1')), 'email_enabled': EMAIL_ENABLED}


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


@app.post('/api/workspaces/{wid}/classes')
async def create_class(wid:str,req:Request):
    d=await body(req)
    title=clean_string(d.get('title',''),'Title')
    code=clean_string(d.get('code',''),'Code',32)
    teacher_email=(d.get('teacher_email') or '').strip().lower()
    with db() as c:
        user=require_workspace(req,c,wid,'class.manage')
        check_workspace_writable(c,wid)
        teacher=user['id']
        if teacher_email:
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


@app.get('/api/workspaces/{wid}/learners')
def list_learners(wid:str,req:Request,class_id:str|None=None):
    with db() as c:
        user=require_workspace(req,c,wid)
        if class_id:
            require_class(req,c,wid,class_id,'roster.view')
            return rows(c,'''SELECT l.* FROM learners l JOIN enrolments e ON e.learner_id=l.id
                             WHERE e.class_id=? AND l.workspace_id=? ORDER BY l.name''',(class_id,wid))
        if membership(c,user['id'],wid)['base_role']=='student':
            return rows(c,'SELECT * FROM learners WHERE workspace_id=? AND linked_user_id=?',(wid,user['id']))
        if not has_permission(c,user['id'],wid,'roster.manage'):
            error('Choose an assigned class to view its roster',403)
        return rows(c,'SELECT * FROM learners WHERE workspace_id=? ORDER BY name',(wid,))


@app.post('/api/workspaces/{wid}/learners')
async def add_learner(wid:str,req:Request):
    d=await body(req)
    name=clean_string(d.get('name',''),'Learner name')
    code=clean_string(d.get('student_code',''),'Student code',50)
    linked=(d.get('linked_email') or '').strip().lower()
    class_id=d.get('class_id')
    with db() as c:
        user=require_workspace(req,c,wid,'roster.manage')
        check_workspace_writable(c,wid)
        linked_id=None
        if linked:
            person=one(c,'SELECT * FROM users WHERE email=?',(linked,))
            if not person or not membership(c,person['id'],wid):
                error('Linked account must already be a workspace member')
            linked_id=person['id']
            if one(c,'SELECT id FROM learners WHERE workspace_id=? AND linked_user_id=?',(wid,linked_id)):
                error('This account is already linked to a learner profile',409)
        sid=uid()
        try:
            c.execute('INSERT INTO learners VALUES (?,?,?,?,?,?)',(sid,wid,name,code,linked_id,now()))
        except sqlite3.IntegrityError:
            error('Learner code is already in use',409)
        if class_id:
            cls=one(c,'SELECT id FROM classes WHERE id=? AND workspace_id=?',(class_id,wid))
            if not cls: error('Unknown class')
            c.execute('INSERT INTO enrolments VALUES (?,?)',(class_id,sid))
        audit(c,wid,user['id'],'learner.created',{'learner_id':sid,'class_id':class_id})
        return {'id':sid}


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
                             WHERE s.workspace_id=? AND l.linked_user_id=? ORDER BY s.starts_at DESC''',(wid,user['id']))
        result=rows(c,'''SELECT s.*,cl.title class_title FROM class_sessions s
                         JOIN classes cl ON cl.id=s.class_id WHERE s.workspace_id=?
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
        c.execute('INSERT INTO class_sessions VALUES (?,?,?,?,?,?,?,?,?)',
                  (sid,wid,cid,title,start.isoformat(timespec='seconds'),end.isoformat(timespec='seconds'),
                   'open' if start<=datetime.now(timezone.utc) else 'scheduled',user['id'],now()))
        c.execute('INSERT INTO challenges VALUES (?,?,?,?)',(uid(),sid,secrets.token_hex(20),now()))
        audit(c,wid,user['id'],'session.created',{'session_id':sid,'class_id':cid,'starts_at':start.isoformat()})
        return {'id':sid}


@app.get('/api/sessions/{sid}')
def get_session(sid:str,req:Request):
    with db() as c:
        user,s=require_session(req,c,sid,'class.view')
        ws=one(c,'SELECT grace_hours FROM workspaces WHERE id=?',(s['workspace_id'],))
        ch=one(c,'SELECT nonce FROM challenges WHERE session_id=?',(sid,))
        roster=rows(c,'''SELECT l.id,l.name,l.student_code,a.status,a.source,a.finalised FROM enrolments e
                         JOIN learners l ON e.learner_id=l.id LEFT JOIN attendance a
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
        if rec and rec['decided_by']==user['id'] and one(c,'SELECT kind FROM workspaces WHERE id=?',(a['workspace_id'],))['kind']!='educator':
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
        audit(c,a['workspace_id'],user['id'],'appeal.reviewed',{'appeal_id':aid,'decision':decision,'reason':reason})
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
        is_workspace_creator = bool(one(c, 'SELECT id FROM workspaces WHERE id=? AND owner_id=?',
                                         (d['workspace_id'], user['id'])))
        is_platform_superadmin = bool(one(c, "SELECT user_id FROM platform_admins WHERE user_id=? AND role='superadmin'",
                                          (user['id'],)))
        owner_superadmin_override = is_self_approval and is_workspace_creator and is_platform_superadmin
        if is_self_approval and not owner_superadmin_override:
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
                                                                   'owner_superadmin_override':owner_superadmin_override})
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
        if target==user['id']:
            error('Self-assignment of custom permissions is prohibited',403)
        for permission in json.loads(role['permissions']):
            if not has_permission(c,user['id'],wid,permission,cid or None):
                error(f'Cannot delegate permission you do not hold: {permission}',403)
        c.execute('INSERT OR IGNORE INTO custom_role_assignments VALUES (?,?,?,?)',(wid,target,role['id'],cid))
        audit(c,wid,user['id'],'role.assigned',{'role_id':role['id'],'user_id':target,'class_id':cid})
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
