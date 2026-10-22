#!/usr/bin/env python3
"""AttendEase — zero third-party server dependencies (Python 3.10+)."""
import csv, hashlib, hmac, io, json, os, secrets, sqlite3, threading, time, urllib.parse
from datetime import datetime, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT=Path(__file__).resolve().parent
DB=Path(os.getenv('ATTENDEASE_DB', str(ROOT/'attendance.db')))
HOST=os.getenv('HOST','0.0.0.0'); PORT=int(os.getenv('PORT','8000'))
DB_LOCK=threading.RLock()
def conn():
 c=sqlite3.connect(DB, timeout=15); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c
def init():
 with DB_LOCK, conn() as c:
  c.executescript('''
  CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE COLLATE NOCASE, password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('teacher','student','superadmin')));
  CREATE TABLE IF NOT EXISTS auth(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expiry INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS classes(id INTEGER PRIMARY KEY, teacher_id INTEGER NOT NULL REFERENCES users(id), name TEXT NOT NULL, subject TEXT NOT NULL, join_code TEXT NOT NULL UNIQUE);
  CREATE TABLE IF NOT EXISTS enrollments(class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE, student_id INTEGER NOT NULL REFERENCES users(id), PRIMARY KEY(class_id,student_id));
  CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES classes(id), token TEXT NOT NULL UNIQUE, start_ts INTEGER NOT NULL, expires_ts INTEGER NOT NULL, closed INTEGER NOT NULL DEFAULT 0);
  CREATE TABLE IF NOT EXISTS attendance(session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, student_id INTEGER NOT NULL REFERENCES users(id), status TEXT NOT NULL CHECK(status IN ('present','absent')), source TEXT NOT NULL CHECK(source IN ('qr','manual')), marked_ts INTEGER NOT NULL, PRIMARY KEY(session_id,student_id));
  ''')
  # Existing installs may have the old two-role CHECK constraint.
  sql=c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()[0]
  if "'superadmin'" not in sql:
   c.executescript('''PRAGMA foreign_keys=OFF; BEGIN; CREATE TABLE users_new(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE COLLATE NOCASE, password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('teacher','student','superadmin'))); INSERT INTO users_new SELECT * FROM users; DROP TABLE users; ALTER TABLE users_new RENAME TO users; COMMIT; PRAGMA foreign_keys=ON;''')
def now(): return int(time.time())
def pw_hash(p):
 salt=secrets.token_bytes(16); d=hashlib.pbkdf2_hmac('sha256',p.encode(),salt,260000)
 return salt.hex()+':'+d.hex()
def verify(p,s):
 try:
  salt,ref=s.split(':'); d=hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),260000)
  return hmac.compare_digest(d,bytes.fromhex(ref))
 except Exception:return False
def row(c,sql,args=()):
 r=c.execute(sql,args).fetchone(); return dict(r) if r else None
def rows(c,sql,args=()):return [dict(x) for x in c.execute(sql,args).fetchall()]
class APIError(Exception):
 def __init__(self, message,code=400):self.message,self.code=message,code
class Handler(BaseHTTPRequestHandler):
 def log_message(self, fmt, *args): print('%s %s'%(self.address_string(),fmt%args))
 def send(self,status=200,data=None,ctype='application/json',headers=None):
  raw=(json.dumps(data,ensure_ascii=False).encode() if ctype=='application/json' else (data if isinstance(data,bytes) else data.encode()))
  self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(raw)));self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','same-origin')
  for k,v in (headers or {}).items():self.send_header(k,v)
  self.end_headers();self.wfile.write(raw)
 def data(self):
  n=int(self.headers.get('Content-Length','0'))
  if n>200000:raise APIError('Request too large',413)
  try:return json.loads(self.rfile.read(n) or b'{}')
  except Exception:raise APIError('Invalid JSON')
 def who(self,c,required=True):
  cookie=cookies.SimpleCookie()
  try:cookie.load(self.headers.get('Cookie',''))
  except Exception:pass
  token=cookie.get('ae_session'); key=hashlib.sha256(token.value.encode()).hexdigest() if token else ''
  user=row(c,'SELECT u.id,u.name,u.email,u.role FROM users u JOIN auth a ON u.id=a.user_id WHERE a.token_hash=? AND a.expiry>?',(key,now()))
  if required and not user:raise APIError('Please log in',401)
  return user
 def teacher(self,u):
  if u['role']!='teacher':raise APIError('Teacher access required',403)
 def klass(self,c,u,cid):
  k=row(c,'SELECT * FROM classes WHERE id=? AND teacher_id=?',(cid,u['id']))
  if not k:raise APIError('Class not found',404)
  return k
 def sess(self,c,u,sid):
  s=row(c,'SELECT s.*,cl.name AS class_name,cl.subject,cl.teacher_id FROM sessions s JOIN classes cl ON s.class_id=cl.id WHERE s.id=? AND cl.teacher_id=?',(sid,u['id']))
  if not s:raise APIError('Session not found',404)
  return s
 def route(self,method):
  path=urllib.parse.urlparse(self.path).path
  if method=='GET' and path in ('/','/checkin'):
   return self.send(200,(ROOT/'index.html').read_bytes(),'text/html; charset=utf-8')
  if method=='GET' and path=='/api/qr':
   import qrcode
   qs=urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query); link=qs.get('url',[''])[0]
   if not link.startswith(('http://','https://')) or len(link)>1500:raise APIError('Bad QR URL')
   buf=io.BytesIO(); qrcode.make(link).save(buf,format='PNG');return self.send(200,buf.getvalue(),'image/png')
  if method=='GET' and path=='/favicon.ico':return self.send(204,b'','image/x-icon')
  if not path.startswith('/api/'):raise APIError('Not found',404)
  d=self.data() if method=='POST' else {}
  with DB_LOCK,conn() as c:
   if path=='/api/auth/register' and method=='POST':
    name=str(d.get('name','')).strip()[:90]; email=str(d.get('email','')).strip().lower();pw=str(d.get('password','')); role=d.get('role')
    if not name or '@' not in email or len(email)>180 or len(pw)<8 or role!='student':raise APIError('Enter your name, valid email, role and a password of at least 8 characters')
    try:
     c.execute('INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)',(name,email,pw_hash(pw),role))
     c.commit()
    except sqlite3.IntegrityError:raise APIError('Email already registered',409)
    return self.login_cookie(c,row(c,'SELECT id,name,email,role FROM users WHERE email=?',(email,)))
   if path=='/api/auth/login' and method=='POST':
    user=row(c,'SELECT * FROM users WHERE email=?',(str(d.get('email','')).strip().lower(),))
    if not user or not verify(str(d.get('password','')),user['password']):raise APIError('Invalid email or password',401)
    return self.login_cookie(c,{k:user[k] for k in ('id','name','email','role')})
   u=self.who(c, path!='/api/me')
   if path=='/api/me' and method=='GET':return self.send(data={'user':u})
   if path=='/api/auth/logout' and method=='POST':
    raw=cookies.SimpleCookie();raw.load(self.headers.get('Cookie',''))
    if 'ae_session' in raw:c.execute('DELETE FROM auth WHERE token_hash=?',(hashlib.sha256(raw['ae_session'].value.encode()).hexdigest(),));c.commit()
    return self.send(data={'ok':True},headers={'Set-Cookie':'ae_session=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax'})
   if path=='/api/admin/teachers' and method=='GET':
    if u['role']!='superadmin':raise APIError('Super admin access required',403)
    return self.send(data={'teachers':rows(c,"SELECT u.id,u.name,u.email,(SELECT COUNT(*) FROM classes cl WHERE cl.teacher_id=u.id) AS classes FROM users u WHERE role='teacher' ORDER BY u.id DESC")})
   if path=='/api/admin/teachers' and method=='POST':
    if u['role']!='superadmin':raise APIError('Super admin access required',403)
    name=str(d.get('name','')).strip()[:90]; email=str(d.get('email','')).strip().lower(); password=str(d.get('password',''))
    if not name or '@' not in email or len(email)>180 or len(password)<12:raise APIError('Name, valid email, and a password of at least 12 characters required')
    try:
     c.execute('INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)',(name,email,pw_hash(password),'teacher'));c.commit()
    except sqlite3.IntegrityError:raise APIError('Email already registered',409)
    return self.send(201,{'ok':True})
   if path=='/api/classes' and method=='GET':
    if u['role']=='teacher':
     data=rows(c,'SELECT cl.*, (SELECT count(*) FROM enrollments e WHERE e.class_id=cl.id) AS students FROM classes cl WHERE teacher_id=? ORDER BY id DESC',(u['id'],))
    else:data=rows(c,'SELECT cl.id,cl.name,cl.subject,cl.join_code FROM classes cl JOIN enrollments e ON e.class_id=cl.id WHERE e.student_id=? ORDER BY cl.id DESC',(u['id'],))
    return self.send(data={'classes':data})
   if path=='/api/classes' and method=='POST':
    self.teacher(u); name=str(d.get('name','')).strip()[:100];sub=str(d.get('subject','')).strip()[:100]
    if not name or not sub:raise APIError('Class name and subject are required')
    code=secrets.token_hex(4).upper();c.execute('INSERT INTO classes(teacher_id,name,subject,join_code) VALUES(?,?,?,?)',(u['id'],name,sub,code));c.commit()
    return self.send(201,{'ok':True})
   if path=='/api/join' and method=='POST':
    if u['role']!='student':raise APIError('Only students can join',403)
    k=row(c,'SELECT id FROM classes WHERE join_code=?',(str(d.get('code','')).strip().upper(),))
    if not k:raise APIError('Invalid class joining code',404)
    c.execute('INSERT OR IGNORE INTO enrollments VALUES (?,?)',(k['id'],u['id']));c.commit();return self.send(data={'ok':True})
   if path=='/api/student/overview' and method=='GET':
    data=rows(c,'''SELECT cl.id,cl.name,cl.subject, COUNT(DISTINCT s.id) as total,
    COUNT(DISTINCT CASE WHEN a.status='present' THEN s.id END) as present
    FROM classes cl JOIN enrollments e ON e.class_id=cl.id LEFT JOIN sessions s ON s.class_id=cl.id AND (s.closed=1 OR s.expires_ts<=?) LEFT JOIN attendance a ON a.session_id=s.id AND a.student_id=?
    WHERE e.student_id=? GROUP BY cl.id ORDER BY cl.id DESC''',(now(),u['id'],u['id']))
    return self.send(data={'stats':data})
   if path=='/api/checkin' and method=='POST':
    if u['role']!='student':raise APIError('Student login required',403)
    token=str(d.get('token','')); s=row(c,'SELECT * FROM sessions WHERE token=?',(token,))
    if not s:raise APIError('Invalid attendance QR code',404)
    if s['closed'] or now()>=s['expires_ts']:raise APIError('This five-minute QR session has expired',410)
    enrolled=row(c,'SELECT 1 AS yes FROM enrollments WHERE class_id=? AND student_id=?',(s['class_id'],u['id']))
    if not enrolled:raise APIError('You must join this class before checking in',403)
    old=row(c,'SELECT * FROM attendance WHERE session_id=? AND student_id=?',(s['id'],u['id']))
    if old:return self.send(data={'ok':True,'already':True})
    c.execute('INSERT INTO attendance VALUES (?,?,?,?,?)',(s['id'],u['id'],'present','qr',now()));c.commit()
    return self.send(data={'ok':True})
   if path=='/api/sessions' and method=='GET':
    self.teacher(u); ss=rows(c,'SELECT s.id,s.class_id,s.start_ts,s.expires_ts,s.closed,cl.name AS class_name,cl.subject,(SELECT count(*) FROM attendance a WHERE a.session_id=s.id AND a.status="present") AS present FROM sessions s JOIN classes cl ON cl.id=s.class_id WHERE cl.teacher_id=? ORDER BY s.id DESC LIMIT 150',(u['id'],))
    return self.send(data={'sessions':ss,'now':now()})
   if path=='/api/sessions' and method=='POST':
    self.teacher(u);cid=int(d.get('class_id',0));self.klass(c,u,cid)
    # Prevent simultaneously active sessions for same class
    active=row(c,'SELECT id FROM sessions WHERE class_id=? AND closed=0 AND expires_ts>?',(cid,now()))
    if active:raise APIError('An active QR session already exists for this class')
    token=secrets.token_urlsafe(28);ts=now();cur=c.execute('INSERT INTO sessions(class_id,token,start_ts,expires_ts) VALUES (?,?,?,?)',(cid,token,ts,ts+300));c.commit()
    return self.send(201,{'id':cur.lastrowid,'token':token,'expires_ts':ts+300,'now':ts})
   parts=path.split('/')
   if len(parts)>=4 and parts[2]=='sessions' and parts[3].isdigit():
    self.teacher(u);sid=int(parts[3]);s=self.sess(c,u,sid)
    if len(parts)==4 and method=='GET':
     roster=rows(c,'''SELECT u.id,u.name,u.email,a.status,a.source,a.marked_ts FROM enrollments e JOIN users u ON u.id=e.student_id LEFT JOIN attendance a ON a.student_id=u.id AND a.session_id=? WHERE e.class_id=? ORDER BY u.name COLLATE NOCASE''',(sid,s['class_id']))
     return self.send(data={'session':s,'roster':roster,'now':now(),'token':s['token'] if not s['closed'] and s['expires_ts']>now() else None})
    if len(parts)==5 and parts[4]=='close' and method=='POST':
     c.execute('UPDATE sessions SET closed=1 WHERE id=?',(sid,));c.commit();return self.send(data={'ok':True})
    if len(parts)==5 and parts[4]=='mark' and method=='POST':
     student=int(d.get('student_id',0));status=d.get('status');
     if status not in ('present','absent'):raise APIError('Choose present or absent')
     if not row(c,'SELECT 1 AS yes FROM enrollments WHERE class_id=? AND student_id=?',(s['class_id'],student)):raise APIError('Student not in this class')
     c.execute('INSERT INTO attendance(session_id,student_id,status,source,marked_ts) VALUES(?,?,?,?,?) ON CONFLICT(session_id,student_id) DO UPDATE SET status=excluded.status,source=excluded.source,marked_ts=excluded.marked_ts',(sid,student,status,'manual',now()));c.commit()
     return self.send(data={'ok':True})
   if len(parts)==4 and parts[2]=='classes' and parts[3].isdigit() and method=='GET':
    self.teacher(u);cid=int(parts[3]);k=self.klass(c,u,cid)
    students=rows(c,'''SELECT u.id,u.name,u.email FROM enrollments e JOIN users u ON e.student_id=u.id WHERE e.class_id=? ORDER BY u.name COLLATE NOCASE''',(cid,))
    return self.send(data={'class':k,'students':students})
   if len(parts)==5 and parts[2]=='classes' and parts[3].isdigit() and parts[4]=='report' and method=='GET':
    self.teacher(u);cid=int(parts[3]);k=self.klass(c,u,cid)
    report=rows(c,'''SELECT u.name,u.email,COUNT(s.id) AS total,COUNT(CASE WHEN a.status='present' THEN 1 END) AS present,COUNT(CASE WHEN a.status='absent' THEN 1 END) AS absent
     FROM enrollments e JOIN users u ON u.id=e.student_id
     LEFT JOIN sessions s ON s.class_id=e.class_id AND (s.closed=1 OR s.expires_ts<=?)
     LEFT JOIN attendance a ON a.student_id=u.id AND a.session_id=s.id
     WHERE e.class_id=? GROUP BY u.id ORDER BY u.name COLLATE NOCASE''',(now(),cid))
    return self.send(data={'class':k,'report':report})
   raise APIError('Endpoint not found',404)
 def login_cookie(self,c,u):
  token=secrets.token_urlsafe(40);c.execute('INSERT INTO auth VALUES (?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),u['id'],now()+14*86400));c.commit()
  secure='; Secure' if self.headers.get('X-Forwarded-Proto')=='https' else ''
  return self.send(data={'user':u},headers={'Set-Cookie':f'ae_session={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={14*86400}{secure}'})
 def do_GET(self):
  try:self.route('GET')
  except APIError as e:self.send(e.code,{'error':e.message})
  except Exception as e:print('ERROR',repr(e));self.send(500,{'error':'Internal server error'})
 def do_POST(self):
  try:
   origin=self.headers.get('Origin'); host=self.headers.get('Host','')
   if origin and urllib.parse.urlparse(origin).netloc!=host:raise APIError('Cross-site request blocked',403)
   self.route('POST')
  except APIError as e:self.send(e.code,{'error':e.message})
  except Exception as e:print('ERROR',repr(e));self.send(500,{'error':'Internal server error'})
if __name__=='__main__':
 init();print(f'AttendEase running at http://localhost:{PORT} (host {HOST})',flush=True);ThreadingHTTPServer((HOST,PORT),Handler).serve_forever()
