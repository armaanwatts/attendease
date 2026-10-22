"""Create the first admin with credentials provided via environment variables."""
import os
import server
email=os.environ.get('ADMIN_EMAIL','').strip().lower()
password=os.environ.get('ADMIN_PASSWORD','')
if not email or '@' not in email or len(password)<16:
    raise SystemExit('Set ADMIN_EMAIL and ADMIN_PASSWORD (at least 16 characters) before running setup.')
server.init()
with server.conn() as c:
    if c.execute("SELECT id FROM users WHERE role='superadmin'").fetchone():
        print('Super admin already exists. No credentials changed.')
    else:
        c.execute('INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)',('Super Admin',email,server.pw_hash(password),'superadmin'))
        c.commit()
        print('Super Admin created:',email)
