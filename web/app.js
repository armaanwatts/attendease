/* AttendEase 2.0 interactive community prototype. No external JS runtime dependencies. */
'use strict';
const $ = (sel, root=document)=>root.querySelector(sel);
const $$ = (sel, root=document)=>[...root.querySelectorAll(sel)];
const esc = val=>String(val??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const when = value=>value?new Date(value).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}):'—';
const short = value=>value?new Date(value).toLocaleDateString(undefined,{month:'short',day:'numeric'}):'—';
const app=$('#app');
let state={publicDemo:false,signupsEnabled:false,setupRequired:false,emailEnabled:false,me:null,wid:null,page:'overview',workspace:null,selectedSession:null,unlocked:null,nav:null,scanTimer:null,scanStream:null};
const ROLES=['owner','admin','teacher','student'];

async function api(path, opts={}){
  const config={credentials:'same-origin',...opts};
  if(config.method && config.method!=='GET'){
    config.headers={'Content-Type':'application/json','X-AttendEase-Request':'1',...(config.headers||{})};
    if(config.body && typeof config.body!=='string') config.body=JSON.stringify(config.body);
  }
  const res=await fetch(path,config);
  let data=await res.json().catch(()=>({detail:'Unexpected server response'}));
  if(!res.ok) throw new Error(data.detail||`Request failed: ${res.status}`);
  return data;
}
function toast(message,bad=false){
  const el=document.createElement('div');el.className='toast'+(bad?' err':'');el.textContent=message;
  $('#toast-stack').append(el);setTimeout(()=>el.remove(),4800);
}
function error(e){console.error(e);toast(e.message||String(e),true)}
const heading=(eyebrow,title,desc='')=>`<div class="eyebrow">${esc(eyebrow)}</div><h1>${esc(title)}</h1>${desc?`<p class="lead">${esc(desc)}</p>`:''}`;
function notice(text,type=''){return `<div class="notice ${type}">${esc(text)}</div>`}
function empty(title,sub=''){return `<div class="empty"><div class="big">◇</div><h3>${esc(title)}</h3><div class="small">${esc(sub)}</div></div>`}
function pill(status){
 let str=String(status||'unconfirmed').toLowerCase();
 let color=/present|accepted|published|verified|personal|approved/.test(str)?'green':/absent|rejected/.test(str)?'red':/unconfirmed|pending|review|demo|pilot|scheduled|late/.test(str)?'amber':'blue';
 return `<span class="pill ${color}">${esc(str.replaceAll('_',' '))}</span>`;
}
function memberRole(){return state.me?.workspaces?.find(w=>w.id===state.wid)?.base_role||'student'}
function hasAdmin(){return ['owner','admin'].includes(memberRole())}
function isStudent(){return memberRole()==='student'}
function workspace(){return state.me?.workspaces?.find(w=>w.id===state.wid)}
function openModal(html){const m=document.createElement('div');m.className='modal-backdrop';m.innerHTML=`<div class="modal" role="dialog" aria-modal="true"><div class="actions right" style="justify-content:end"><button class="btn ghost" data-click="close-modal" aria-label="Close">✕</button></div>${html}</div>`;document.body.append(m);return m}
function closeModal(){document.querySelector('.modal-backdrop')?.remove()}
function button(label,click,extra=''){return `<button class="btn ${extra}" data-click="${esc(click)}">${label}</button>`}
function field(label,name,type='text',value='',extra=''){return `<div class="field"><label for="${esc(name)}">${esc(label)}</label><input id="${esc(name)}" name="${esc(name)}" type="${esc(type)}" value="${esc(value)}" ${extra}></div>`}
function markDirty(){/* Reserved for unsaved-form reminders. */}
function saveSnapshot(){localStorage.setItem('ae_snapshot',JSON.stringify(state.me))}

async function boot(){
 try{const status=await api('/api/health');state.publicDemo=Boolean(status.public_demo);state.signupsEnabled=Boolean(status.signups_enabled)}catch{}
 try{const setup=await api('/api/setup/status');state.setupRequired=Boolean(setup.required);state.emailEnabled=Boolean(setup.email_enabled)}catch{}
 if(navigator.serviceWorker?.register){navigator.serviceWorker.register('/sw.js').catch(console.warn)}
 window.addEventListener('online',()=>{toast('Back online — you can synchronise pending attendance');syncClaims().catch(()=>{});render();});
 window.addEventListener('offline',()=>{toast('Offline mode enabled');render()});
 const params=new URLSearchParams(location.search);
 const qr=params.get('qr');
 if(qr){sessionStorage.setItem('ae_incoming_qr',qr);history.replaceState(null,'','/');}
 try{const data=await api('/api/me');state.me=data;saveSnapshot();state.wid=localStorage.getItem('ae_workspace')||data.workspaces[0]?.id;}
 catch(e){if(!navigator.onLine){try{state.me=JSON.parse(localStorage.getItem('ae_snapshot')||'null');state.wid=localStorage.getItem('ae_workspace')}catch{}}}
 if(!state.me){renderLogin(state.setupRequired?'setup':'login');return}
 if(!dataWorkspace())state.wid=state.me.workspaces[0]?.id;
 if(sessionStorage.getItem('ae_incoming_qr'))state.page='checkin';
 await render();
 if(navigator.onLine)syncClaims().catch(()=>{});
}
function dataWorkspace(){return state.me?.workspaces?.some(w=>w.id===state.wid)}
function renderLogin(mode='login'){
 if(state.setupRequired && !state.publicDemo)mode='setup';
 if(state.publicDemo)mode='login';
 const recovery = mode==='recover' || mode==='reset';
 const title=mode==='setup'?'Activate your owner account':mode==='register'?'Create an educator workspace':mode==='recover'?'Reset your password':mode==='reset'?'Choose a new password':'Sign in to your workspace';
 app.innerHTML=`<div class="login-wrap"><div class="login-art">
  <div class="brand"><img class="brand-symbol" src="/static/logo-mark.webp" alt=""/><div>AttendEase<div class="brand-sub">EDUCATION PLATFORM</div></div></div>
  <div><div class="eyebrow" style="color:#9adfd6">Attend. Learn. Thrive.</div>
  <h1>Classroom attendance,<br><span>without friction.</span></h1>
  <p>Built for educators, schools and universities. Online when you need it. Offline when you don't.</p></div>
  <div class="login-extra tiny" style="color:#9fb4cb">Open-source · Offline-first · Institution-controlled</div></div>
  <div class="login-panel"><div class="login-form">
  <div class="eyebrow">Welcome to AttendEase</div><h2>${title}</h2>
  <p class="muted small">${state.publicDemo?'Synthetic records only — public demonstration.':mode==='setup'?'Confirm the installation setup code and verify ownership of the registered email address.':recovery?'Verification codes expire in 10 minutes and can only be used once.':'Sign in securely to access your workspace.'}</p>
  <form data-form="${mode}" class="stack">
  ${mode==='register'?field('Your name','name','text','','required'):''}
  ${field('Email address','email','email','','required autocomplete="email"')}
  ${mode==='setup'?field('Installation setup code','code','text','','required inputmode="numeric" pattern="[0-9]{10}" maxlength="10" autocomplete="off"'):''}
  ${mode==='setup' && state.emailEnabled?field('Email verification code','email_code','text','','required inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code"'):''}
  ${mode==='reset'?field('Email verification code','code','text','','required inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="one-time-code"'):''}
  ${!['recover'].includes(mode)?field(mode==='setup'||mode==='reset'?'New password (14+ characters)':'Password','password','password','','required minlength="'+(mode==='setup'||mode==='reset'?'14':'8')+'" autocomplete="'+(mode==='login'?'current-password':'new-password')+'"'):''}
  <button class="btn primary" type="submit" style="padding:14px">${mode==='setup'?'Activate account':mode==='recover'?'Send reset code':mode==='reset'?'Update password':mode==='register'?'Create workspace':'Sign in'} →</button></form>
  ${mode==='setup' && state.emailEnabled?'<button type="button" class="btn outline" data-click="send-owner-email-code">Email my verification code</button>':''}
  ${mode==='login' && state.emailEnabled?'<div class="actions"><button class="btn ghost" data-click="auth:recover">Forgot password?</button></div>':''}
  ${recovery?'<div class="actions"><button class="btn ghost" data-click="auth:login">Back to sign in</button></div>':''}
  ${mode==='setup' && !state.emailEnabled?'<div class="notice warn">Email delivery has not been configured. The setup code alone does not verify email ownership. Do not onboard other users.</div>':''}
  ${state.publicDemo?'<div class="notice warn">Synthetic classroom information only. Do not enter real student data.</div>':state.signupsEnabled?`<div class="divider"></div><div class="actions"><button class="btn outline" data-click="auth:${mode==='register'?'login':'register'}">${mode==='register'?'Already have an account? Sign in':'Create educator account'}</button></div>`:'<p class="muted small">Public registration is currently disabled.</p>'}
  </div></div></div>`;
}

function renderShell(){
 const w=workspace();
 const tabs=isStudent()?[
 ['overview','⌂','Home'],['checkin','▣','Check in'],['my-attendance','◷','My records'],['offline','⇅','Offline']
 ]:[
 ['overview','⌂','Overview'],['classes','▦','Classes'],['sessions','▣','Sessions'],
 ['learners','♙','Learners'],['reports','▥','Reports'],['appeals','⚖','Cases'],['offline','⇅','Offline'],
 ...(hasAdmin()?[['roles','♧','Roles'],['settings','⚙','Settings']]:[])
 ];
 if(!tabs.some(x=>x[0]===state.page))state.page='overview';
 app.innerHTML=`<div class="layout"><aside class="sidebar">
 <div class="brand"><img class="brand-symbol" src="/static/logo-mark.webp" alt=""/><div>AttendEase<div class="brand-sub">EDUCATION PLATFORM</div></div></div>
 <div class="side-menu" style="display:block"><div class="nav-caption">Workspace</div>${tabs.map(([id,icon,label])=>`<button class="nav-button ${state.page===id?'active':''}" data-click="nav:${id}"><span class="glyph">${icon}</span>${label}</button>`).join('')}</div>
 <div class="sidebar-footer"><div class="small"><span class="online-dot ${navigator.onLine?'':'off'}"></span>${navigator.onLine?'Connected':'Offline'}</div><p class="muted tiny" style="margin-top:10px">Your classroom. Your attendance. Your control.</p></div>
 </aside><main class="main"><header class="topbar"><div class="actions">
 <select id="workspace-select" class="top-select" aria-label="Choose workspace">${(state.me?.workspaces||[]).map(item=>`<option value="${esc(item.id)}" ${item.id===state.wid?'selected':''}>${esc(item.name)}</option>`).join('')}</select>
 ${state.publicDemo?'':'<button class="btn ghost" data-click="new-workspace" title="Create workspace" aria-label="Create workspace">＋</button>'} <span class="pill ${['demo','pilot'].includes(w?.status)?'amber':'green'} hide-mobile">${esc(w?.status||'')}</span></div>
 <div class="topbar-right"><span class="muted tiny hide-mobile">${esc(state.me?.user?.name||'Offline')}</span><div class="avatar">${esc((state.me?.user?.name||'U')[0].toUpperCase())}</div><button data-click="logout" class="btn ghost" title="Sign out">↪</button></div>
 </header><div class="page">${state.publicDemo?`<div class="demo-banner" role="note">ATTENDEASE 2.0 · SUBMISSION DEMO · Synthetic data only. Shared changes can reset.</div>`:''}<div id="content"></div></div></main></div>`;
 // Mobile nav overrides side-menu default inline block.
 if(matchMedia('(max-width:820px)').matches){$('.side-menu').style.display='flex'}
}
async function render(){
 if(!state.me){renderLogin();return}
 renderShell();const dest=$('#content');
 if(!navigator.onLine && !['offline','checkin','overview'].includes(state.page)){
    dest.innerHTML=heading('Offline mode',"You're offline",'Offline QR scanning and prepared manual sessions remain available.')+
      notice('Online dashboards and reports need connectivity. Choose Offline from the navigation.','warn')+`<p>${button('Go to offline workspace','nav:offline','primary')}</p>`;return;
 }
 dest.innerHTML=`<div class="boot" style="padding:90px 0">Loading ${esc(state.page)}…</div>`;
 try{
  if(state.page==='overview')await pageOverview(dest);
  else if(state.page==='classes')await pageClasses(dest);
  else if(state.page==='sessions')await pageSessions(dest);
  else if(state.page==='learners')await pageLearners(dest);
  else if(state.page==='reports')await pageReports(dest);
  else if(state.page==='roles')await pageRoles(dest);
  else if(state.page==='appeals')await pageAppeals(dest);
  else if(state.page==='settings')await pageSettings(dest);
  else if(state.page==='checkin')await pageCheckin(dest);
  else if(state.page==='my-attendance')await pageMyAttendance(dest);
  else if(state.page==='offline')await pageOffline(dest);
 }catch(e){dest.innerHTML=heading('Something went wrong','Unable to load this view')+notice(e.message,'danger')+`<p>${button('Try again','refresh','primary')}</p>`;}
}
async function pageOverview(dest){
 if(!navigator.onLine){dest.innerHTML=heading('Offline ready',"You're using AttendEase offline",'Prepared QR sessions and manual attendance can still work.')+
  notice('Local attendance saves are provisional until they reach the server.','warn')+`<p>${button('Open offline tools','nav:offline','primary')}</p>`;return}
 const d=await api(`/api/workspaces/${state.wid}/overview`);state.workspace=d.workspace;
 if(isStudent()){
  const a=await api(`/api/workspaces/${state.wid}/my-attendance`);
  dest.innerHTML=heading('Student dashboard',`Welcome back, ${state.me.user.name.split(' ')[0]}`,'Your check-ins, records and attendance progress.')+
  `<div class="hero"><div><h2>Ready for your next class?</h2><p>Scan the attendance QR and keep track of your check-in status — even when connectivity is limited.</p><p>${button('Scan class QR','nav:checkin','green')} ${button('My attendance','nav:my-attendance','outline')}</p></div><div class="hero-mark">▣</div></div>`+
  `<div class="grid three" style="margin-top:18px">${statCard(a.summary?.present??0,'Confirmed sessions','✓')}${statCard(a.summary?.unconfirmed??0,'Unconfirmed records','◷')}${statCard(a.summary?.lower_pct==null?'—':a.summary.lower_pct+'%','Confirmed minimum','↗')}</div>`;return;
 }
 dest.innerHTML=heading('Workspace overview',`Good to see you, ${state.me.user.name.split(' ')[0]}`,'Manage attendance, classes and student records in one place.')+
 `<div class="hero"><div><div class="eyebrow" style="color:#9fe9de">ATTENDANCE MADE SIMPLE</div><h2 style="font-size:1.65rem">Ready for your next class?</h2><p>Start a QR session, manage your roster or prepare a class for offline attendance.</p><p class="actions">${button('Create attendance session','new-session','green')} ${button('Prepare offline','nav:offline','outline')}</p></div><div class="hero-mark">✓</div></div>`+
 (d.workspace.status==='demo'?`<p style="margin-top:17px">${notice('This institution has not been verified. It is demo-only; do not import real student information.','warn')}</p>`:d.workspace.status==='pilot'?`<p style="margin-top:17px">${notice('University pilot active. Not independently institution-verified. Use only data you are authorised to manage; security review and MFA are not complete.','warn')}</p>`:'')+
 `<div class="grid three" style="margin-top:18px">${statCard(d.stats.classes,'Accessible classes','▦')}${statCard(d.stats.sessions,'Recent sessions','▣')}${statCard(d.stats.learners||'—','Workspace learners','♙')}</div>`+
 `<div class="section-head"><h2>Recent sessions</h2>${button('View all','nav:sessions','soft')}</div><div class="card">${d.recent_sessions.length?d.recent_sessions.map(s=>rowCard('▣',s.title,s.class_title+' · '+when(s.starts_at),pill(s.state),`session:${s.id}`)).join(''):empty('No sessions yet','Create a class and start a session.')}</div>`;
}
function statCard(v,label,icon){return `<div class="card"><div class="badge-circle">${icon}</div><div class="stat">${esc(v)}</div><div class="small muted">${esc(label)}</div></div>`}
function rowCard(icon,title,desc,right='',action=''){
 return `<div class="list-row"><div class="actions"><span class="badge-circle">${icon}</span><div><div class="strong small">${esc(title)}</div><div class="muted tiny" style="margin-top:4px">${esc(desc)}</div></div></div><div class="actions">${right} ${action?`<button data-click="${esc(action)}" class="btn outline">Open →</button>`:''}</div></div>`;
}
async function pageClasses(dest){
 const classes=await api(`/api/workspaces/${state.wid}/classes`);
 dest.innerHTML=heading('Academics','Classes & subjects','Everything starts with a class roster and assigned educator.')+
 `<div class="section-head"><h2>My classes <span class="pill">${classes.length}</span></h2>${hasAdmin()?button('+ New class','new-class','primary'):''}</div>
 <div class="grid two">${classes.map(c=>`<div class="card"><div class="actions" style="justify-content:space-between"><span class="logo-badge">${esc(c.code)}</span><span class="pill blue">Class</span></div><h2 style="margin:18px 0 7px">${esc(c.title)}</h2><div class="muted small">Teacher: ${esc(c.teacher_name||'Unassigned')}</div><div class="line"></div><div class="actions">${button('View roster',`roster:${c.id}`,'outline')}${button('Start session',`quick-session:${c.id}`,'primary')}</div></div>`).join('')||empty('No classes yet','Ask your administrator to create a class.')}</div>`;
}
async function pageLearners(dest,clsId){
 const available=await api(`/api/workspaces/${state.wid}/classes`);
 let cid=clsId||state.rosterClass||available[0]?.id;
 state.rosterClass=cid;
 if(!cid){dest.innerHTML=heading('Academic roster','Learners')+empty('No classes available');return}
 const roster=await api(`/api/workspaces/${state.wid}/learners?class_id=${encodeURIComponent(cid)}`);
 dest.innerHTML=heading('Academic roster','Learners','Student records exist even when learners do not have their own accounts.')+
 `<div class="section-head"><h2>${esc(available.find(c=>c.id===cid)?.title||'Class roster')}</h2><div class="actions"><select id="roster-class" class="top-select">${available.map(c=>`<option value="${esc(c.id)}" ${cid===c.id?'selected':''}>${esc(c.title)}</option>`).join('')}</select>${hasAdmin()?button('+ Add learner','new-learner','primary'):''}</div></div>`+
 `<div class="card">${roster.map(l=>rowCard('♙',l.name,'Student code: '+l.student_code,l.linked_user_id?pill('Account linked'):pill('Roster only'))).join('')||empty('No learners','Add students to this class roster.')}</div>`;
}
async function pageSessions(dest){
 const sessions=await api(`/api/workspaces/${state.wid}/sessions`);
 dest.innerHTML=heading('Daily operations','Attendance sessions','Start, monitor and reconcile attendance from one workspace.')+
 `<div class="section-head"><h2>All sessions <span class="pill">${sessions.length}</span></h2>${button('+ New session','new-session','primary')}</div>`+
 `<div class="card">${sessions.map(s=>rowCard('▣',s.title,s.class_title+' · '+when(s.starts_at),pill(s.state),`session:${s.id}`)).join('')||empty('No sessions','Create your first attendance session.')}</div>`;
}
async function showSession(sid){
 state.selectedSession=sid;state.page='sessions';renderShell();const dest=$('#content');
 dest.innerHTML='<div class="boot">Loading session…</div>';
 try{
 const d=await api(`/api/sessions/${sid}`);const s=d.session;
 const missing=d.roster.filter(r=>!r.status);const resolved=d.roster.filter(r=>r.status);
 const qrUrl=`/api/sessions/${encodeURIComponent(sid)}/qr.png`;
 dest.innerHTML=`<div class="eyebrow">Attendance / Session</div><div class="actions" style="justify-content:space-between;align-items:start"><div><h1>${esc(s.title)}</h1><p class="lead">${when(s.starts_at)} – ${when(s.ends_at)} · ${esc(s.state)}</p></div>${button('← All sessions','nav:sessions','outline')}</div>
 <div class="grid three">${statCard(d.roster.length,'Enrolled','♙')}${statCard(resolved.length,'Recorded','✓')}${statCard(missing.length,'Unconfirmed','◷')}</div>
 <div class="grid two" style="margin-top:20px">
 <div class="card"><h2>Session QR</h2><p class="muted small">Students with offline-ready apps can store a check-in claim and sync later. QR validity never proves physical presence.</p>
 <img class="qr-img" src="${qrUrl}" alt="QR for the session"><p class="small muted center" style="margin-top:12px">QR check-in challenge · session-specific</p>
 <div class="actions" style="justify-content:center">${button('Copy QR token',`copy-token:${sid}`,'outline')}${button('Prepare offline',`prepare:${sid}`,'primary')}</div>
 <p class="tiny muted center" style="margin-top:12px">Grace period deadline: ${esc(when(d.deadline))}</p></div>
 <div class="card"><h2>Teacher checklist</h2><div class="stack">${notice('Accepted offline claims become Present after server checks. Missing claims stay Unconfirmed until reconciliation.','good')}
 <p class="small">For each student choose a manual status, or finalise unconfirmed attendance once the session is over.</p>
 <div class="actions">${button('Finalise selected absences',`bulk-absent:${sid}`,'outline')}${button('Open offline tools','nav:offline','soft')}</div>
 <div class="offline-note">Batch actions require a reason. Contested or previously finalised records must be reviewed individually.</div></div></div></div>
 <div class="section-head"><h2>Session roster</h2><span class="pill">${d.roster.length} learners</span></div>
 <div class="table-wrap"><table><thead><tr><th>Student</th><th>Code</th><th>Attendance</th><th>Action</th></tr></thead><tbody>${d.roster.map(l=>`<tr><td><strong>${esc(l.name)}</strong></td><td>${esc(l.student_code)}</td><td>${pill(l.status||'unconfirmed')}</td><td><div class="actions">${l.finalised?'<span class="tiny muted">Finalised</span>':`<button class="btn soft" data-click="manual:${sid}:${l.id}:present">Present</button><button class="btn outline" data-click="manual:${sid}:${l.id}:absent">Absent</button>`}</div></td></tr>`).join('')}</tbody></table></div>
 <div class="section-head"><h2>Claims received</h2><span class="pill">${d.claims.length}</span></div>
 <div class="card">${d.claims.slice(0,25).map(c=>rowCard('⇅',c.learner_id,c.reason,pill(c.status))).join('')||empty('No check-in claims yet','Claims appear as devices synchronise.')}</div>`;
 state.currentSessionData=d;
 }catch(e){dest.innerHTML=heading('Error','Session unavailable')+notice(e.message,'danger')}
}
async function pageReports(dest){
 const s=await api(`/api/workspaces/${state.wid}/sessions`);
 dest.innerHTML=heading('Insights & exports','Attendance reports','Audit-friendly records with explicit unresolved attendance.')+
 `<div class="grid three">${statCard(s.length,'Sessions in view','▣')}${statCard(s.filter(s=>new Date(s.ends_at)<new Date()).length,'Completed sessions','✓')}${statCard(s.filter(s=>new Date(s.ends_at)>new Date()).length,'Upcoming / active','◷')}</div>
 <div class="section-head"><h2>Export</h2></div><div class="card"><h3>Attendance CSV</h3><p class="muted small">Contains accessible classes, sessions, learners, status and source. Unconfirmed records remain visible.</p><a class="btn primary" href="/api/workspaces/${encodeURIComponent(state.wid)}/reports.csv">↓ Export CSV</a></div>
 <div class="section-head"><h2>Data integrity</h2></div>${notice('Reports represent recorded attendance outcomes, not independently verified physical presence. Student percentage ranges are provisional until all required sessions are reconciled.','warn')}`;
}
async function pageRoles(dest){
 const data=await api(`/api/workspaces/${state.wid}/roles`);
 const members=await api(`/api/workspaces/${state.wid}/members`);
 const drafts=data.drafts.map(d=>({...d,permissions:JSON.parse(d.permissions)}));
 state.rolesData={...data,drafts,members};
 dest.innerHTML=heading('Governance','Custom roles & permissions','Institutions define roles; publication requires a different authorised approver.')+
 `<div class="section-head"><h2>Published roles</h2>${button('+ Draft role','new-role','primary')}</div>
 <div class="card">${data.roles.map(r=>rowCard('♧',r.name,`Version ${r.version} · ${r.permissions.length} permissions`,pill('published'),`role-detail:${r.id}`)).join('')||empty('No custom roles yet','Create a draft role using the permission editor.')}</div>
 <div class="section-head"><h2>Role publication queue</h2><span class="pill">${drafts.filter(d=>d.status==='pending').length} pending</span></div>
 <div class="card">${drafts.map(d=>`<div class="list-row"><div><strong>${esc(d.name)}</strong><div class="muted tiny">${esc(d.permissions.join(' · ')||'No permissions')} · ${when(d.created_at)}</div></div><div class="actions">${pill(d.status)}${d.status==='pending'?button('Publish',`publish:${d.id}`,'outline'):''}</div></div>`).join('')||empty('No drafts')}</div>
 <div class="section-head"><h2>Workspace members</h2></div><div class="card">${members.map(m=>rowCard('♙',m.name,m.email,pill(m.base_role))).join('')}</div>
 <p class="notice warn" style="margin-top:19px">Protected owner, recovery and audit permissions cannot be added to custom roles. This prototype implements a limited publishing workflow; the full independent critical-action approvals from the blueprint are not yet production-ready.</p>`;
}
async function pageAppeals(dest){
 const appeals=await api(`/api/workspaces/${state.wid}/appeals`);
 dest.innerHTML=heading('Academic review','Correction cases','Review student disputes through documented, auditable decisions.')+
 `<div class="grid three">${statCard(appeals.length,'All cases','⚖')}${statCard(appeals.filter(a=>a.status==='open').length,'Open cases','◷')}${statCard(appeals.filter(a=>a.status!=='open').length,'Reviewed','✓')}</div>
 <div class="section-head"><h2>Requests</h2></div><div class="card">${appeals.map(a=>`<div class="list-row"><div><strong>${esc(a.learner_name)} — ${esc(a.session_title)}</strong><p class="small muted" style="margin:6px 0">${esc(a.reason)}</p><div class="tiny muted">${when(a.created_at)}</div></div><div class="actions">${pill(a.status)}${a.status==='open'&&hasAdmin()?button('Review',`review-appeal:${a.id}`,'primary'):''}</div></div>`).join('')||empty('No correction cases')}</div>
 ${!hasAdmin()?notice('Only independently authorised reviewers can decide student disputes. Contact your institution administrator if you need escalation.'):''}`;
 state.appeals=appeals;
}
async function pageSettings(dest){
 const d=await api(`/api/workspaces/${state.wid}/overview`);const w=d.workspace;
 const audits=await api(`/api/workspaces/${state.wid}/audit`);
 dest.innerHTML=heading('Institution controls','Workspace settings','Govern attendance deadlines and inspect administrative changes.')+
 `<div class="grid two"><div class="card"><h2>Attendance policy</h2><form data-form="settings">
 ${field('QR synchronisation grace (hours)','grace_hours','number',w.grace_hours,'min="1" max="72"')}
 ${field('Reconciliation deadline (hours)','reconciliation_hours','number',w.reconciliation_hours,'min="1" max="168"')}
 ${field('IANA time zone','timezone','text',w.timezone)}<button class="btn primary" type="submit">Save changes</button></form>
 </div><div class="card"><h2>Workspace identity</h2><p><strong>${esc(w.name)}</strong></p><p class="small muted">Type: ${esc(w.kind)}<br>Verification: ${esc(w.status)}</p>
 ${notice(w.status==='demo'?'Verification pending: demo-only institutional workspace.':w.status==='pilot'?'University pilot active; independent institution verification and security review remain pending. Use only authorised data.':'Workspace active.',(w.status==='demo'||w.status==='pilot')?'warn':'good')}</div></div>
 <div class="section-head"><h2>Recent audit events</h2></div><div class="card">${audits.slice(0,30).map(a=>rowCard('◷',a.event,(a.actor||'System')+' · '+when(a.created_at))).join('')||empty('No audit events')}</div>`;
}
async function pageCheckin(dest){
 const pending=await getAll('claims');
 dest.innerHTML=heading('Student check-in','Scan your class QR','Offline QR claims are stored on this device and sent to the server when connectivity returns.')+
 `<div class="grid two"><div class="card"><div class="badge-circle">▣</div><h2 style="margin-top:17px">Scan QR with your camera</h2>
 <p class="muted small">When available, the in-app scanner reads the QR without contacting a server. On some devices you can also use the phone's native camera to open the cached AttendEase app.</p>
 <video id="scanner-video" class="camera hide" playsinline muted></video><div class="actions">${button('Start QR scanner','start-scan','primary')}${button('Stop','stop-scan','outline')}</div>
 <div class="line"></div><form data-form="checkin"><div class="field"><label>Or paste an AttendEase QR challenge</label><textarea name="token" id="checkin-token" rows="3" placeholder="AE2:... (or a complete QR link)" required></textarea></div><button class="btn soft" type="submit">Save check-in</button></form>
 </div><div class="card"><h2>Pending on this device</h2><div class="big-number">${pending.length}</div><p class="muted small">Items remain here until the server acknowledges them. Rejected items are reported individually.</p>${button('Synchronise now','sync-claims','green')}
 <div class="line"></div><h3>Understanding your status</h3><div class="stack small"><div>${pill('pending')} Locally saved, not submitted</div><div>${pill('accepted')} Server-accepted attendance claim</div><div>${pill('review')} Awaiting authorised review</div></div></div></div>`;
 const incoming=sessionStorage.getItem('ae_incoming_qr');
 if(incoming){sessionStorage.removeItem('ae_incoming_qr');await queueClaim(incoming);}
}
async function pageMyAttendance(dest){
 const a=await api(`/api/workspaces/${state.wid}/my-attendance`);
 const appeals=await api(`/api/workspaces/${state.wid}/appeals`);
 if(!a.learner){dest.innerHTML=heading('Student records','No learner profile linked')+notice('Ask your institution to link your account to an enrolled learner record.');return;}
 dest.innerHTML=heading('My learning','Attendance & history','See confirmed records, unconfirmed sessions and corrections.')+
 `<div class="grid three">${statCard(a.summary?.present??0,'Confirmed Present','✓')}${statCard(a.summary?.unconfirmed??0,'Unconfirmed','◷')}${statCard(a.summary?.total??0,'Sessions elapsed','▣')}</div>
 ${a.summary?.lower_pct==null?'':`<div class="card" style="margin-top:20px"><h2>Provisional attendance range</h2><div class="big-number">${a.summary.lower_pct}% – ${a.summary.upper_pct}%</div><div class="progress" style="margin:13px 0"><span style="width:${a.summary.lower_pct}%"></span></div><p class="muted small">This range treats unresolved records as either Present or not Present. Your institution may apply additional academic policies.</p></div>`}
 <div class="section-head"><h2>Session history</h2></div><div class="card">${a.entries.map(e=>`<div class="list-row"><div><div class="strong">${esc(e.title)}</div><div class="muted tiny">${esc(e.class_title)} · ${when(e.starts_at)}</div></div><div class="actions">${pill(e.status)}${button('Dispute',`appeal:${e.session_id}`,'outline')}</div></div>`).join('')||empty('No sessions yet')}</div>
 <div class="section-head"><h2>My correction requests</h2></div><div class="card">${appeals.map(a=>rowCard('◷',a.session_title,a.reason,pill(a.status))).join('')||empty('No correction requests')}</div>`;
}

/* IndexedDB and offline encryption helpers. These reduce exposure but aren't a substitute for device security. */
function localDb(){return new Promise((resolve,reject)=>{
 const request=indexedDB.open('attendease-offline-v2',1);
 request.onupgradeneeded=()=>{const db=request.result;if(!db.objectStoreNames.contains('claims'))db.createObjectStore('claims',{keyPath:'claim_id'});if(!db.objectStoreNames.contains('packs'))db.createObjectStore('packs',{keyPath:'id'});};
 request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);
})}
async function getAll(store){const database=await localDb();return new Promise((resolve,reject)=>{const tx=database.transaction(store,'readonly');const r=tx.objectStore(store).getAll();r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);tx.oncomplete=()=>database.close()})}
async function getItem(store,id){const database=await localDb();return new Promise((resolve,reject)=>{const tx=database.transaction(store,'readonly');const r=tx.objectStore(store).get(id);r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);tx.oncomplete=()=>database.close()})}
async function storeItem(store,value){const database=await localDb();return new Promise((resolve,reject)=>{const tx=database.transaction(store,'readwrite');tx.objectStore(store).put(value);tx.oncomplete=()=>{database.close();resolve()};tx.onerror=()=>reject(tx.error)})}
async function removeItem(store,id){const database=await localDb();return new Promise((resolve,reject)=>{const tx=database.transaction(store,'readwrite');tx.objectStore(store).delete(id);tx.oncomplete=()=>{database.close();resolve()};tx.onerror=()=>reject(tx.error)})}
function bytesToB64(bytes){let out='';for(const b of bytes)out+=String.fromCharCode(b);return btoa(out)}
function b64ToBytes(s){return Uint8Array.from(atob(s),x=>x.charCodeAt(0))}
async function deriveKey(pass,salt){const material=await crypto.subtle.importKey('raw',new TextEncoder().encode(pass),'PBKDF2',false,['deriveKey']);return crypto.subtle.deriveKey({name:'PBKDF2',salt,iterations:210000,hash:'SHA-256'},material,{name:'AES-GCM',length:256},false,['encrypt','decrypt'])}
async function encryptPack(obj,pass){const salt=crypto.getRandomValues(new Uint8Array(16));const iv=crypto.getRandomValues(new Uint8Array(12));const key=await deriveKey(pass,salt);const ciphertext=await crypto.subtle.encrypt({name:'AES-GCM',iv},key,new TextEncoder().encode(JSON.stringify(obj)));return {salt:bytesToB64(salt),iv:bytesToB64(iv),cipher:bytesToB64(new Uint8Array(ciphertext))}}
async function decryptPack(row,pass){const key=await deriveKey(pass,b64ToBytes(row.salt));const buffer=await crypto.subtle.decrypt({name:'AES-GCM',iv:b64ToBytes(row.iv)},key,b64ToBytes(row.cipher));return JSON.parse(new TextDecoder().decode(buffer))}
async function saveDecryptedPack(pack,pass){const encrypted=await encryptPack(pack,pass);await storeItem('packs',{id:pack.session.id,title:pack.session.title,wid:pack.session.workspace_id,...encrypted,prepared_at:new Date().toISOString()})}
async function pageOffline(dest){
 const packs=(await getAll('packs')).filter(p=>p.wid===state.wid);
 const claims=await getAll('claims');
 const isTeacher=!isStudent();
 let sessionOptions='';if(navigator.onLine&&isTeacher){
 try{const sessions=await api(`/api/workspaces/${state.wid}/sessions`);sessionOptions=sessions.map(s=>`<option value="${esc(s.id)}" ${s.id===state.preferredSession?'selected':''}>${esc(s.title)} · ${esc(s.class_title)}</option>`).join('')}catch{}}
 dest.innerHTML=heading('Offline mode','Attendance without internet','Prepare ahead, capture locally, and reconcile after connectivity returns.')+
 `<div class="notice ${navigator.onLine?'good':'warn'}">${navigator.onLine?'Connected. You can prepare new sessions and synchronise saved work.':'Offline. Prepared session packs remain available; official records update after synchronisation.'}</div>
 <div class="grid three" style="margin-top:18px">${statCard(packs.length,'Prepared teacher sessions','▦')}${statCard(claims.length,'Unsent QR claims','▣')}${statCard(navigator.onLine?'Online':'Offline','Connection','⇅')}</div>
 ${isTeacher?`<div class="section-head"><h2>Prepare a teacher session</h2></div><div class="card"><p class="muted small">Prepare while online. Rosters, QR and offline manual changes are stored in a password-encrypted local pack. You must retain the passphrase.</p>
 ${sessionOptions?`<form data-form="prepare"><div class="form-grid"><div class="field"><label>Session</label><select name="sid" required>${sessionOptions}</select></div>${field('Offline passphrase (10+ characters)','pass','password','','required minlength="10"')}</div><button class="btn primary" type="submit">Encrypt and save offline pack</button></form>`:notice('Connect to the internet to prepare a session. You can still unlock previously prepared packs.','warn')}</div>
 <div class="section-head"><h2>Prepared on this device</h2></div><div class="card">${packs.map(p=>rowCard('▦',p.title,'Prepared '+when(p.prepared_at),pill('Encrypted'),`unlock:${p.id}`)).join('')||empty('No prepared sessions','Prepare a class while online to use it offline.')}</div>`:''}
 <div class="section-head"><h2>Local QR check-ins</h2></div><div class="card"><p class="muted small">${claims.length} check-in claim(s) are stored locally. They can be synchronised while signed in to the correct account.</p><div class="actions">${button('Synchronise QR claims','sync-claims','green')}${isStudent()?button('Scan QR','nav:checkin','outline'):''}</div></div>
 ${state.unlocked?.pack?.session?.workspace_id===state.wid?renderUnlockedPack():''}
 <div class="section-head"><h2>Offline security note</h2></div><div class="offline-note">Teacher packs use password-derived AES-GCM encryption and remain local to this browser/device. A stolen unlocked device or compromised browser may expose data. Offline permissions cannot be remotely revoked until reconnecting; prepare only necessary class data. Browser storage may be evicted.</div>`;
}
function renderUnlockedPack(){
 const {pack}=state.unlocked;
 return `<div class="section-head"><h2>Unlocked: ${esc(pack.session.title)}</h2><span class="pill amber">Locally prepared</span></div>
 <div class="grid two"><div class="card"><h3>Offline classroom QR</h3><img class="qr-img" src="${pack.qrData}" alt="Pre-signed offline session QR"><p class="muted tiny center">Students can scan this code using their offline-ready AttendEase app. No teacher–student acknowledgement occurs until syncing.</p></div>
 <div class="card"><h3>Manual changes (${pack.ops.length})</h3><p class="muted small">Saved in this encrypted pack. Reopen using your passphrase after closing the app.</p>${button('Synchronise manual changes','sync-manual','green')}</div></div>
 <div class="section-head"><h2>Offline roster</h2></div><div class="card">${pack.roster.map(l=>{
 const record=[...pack.ops].reverse().find(x=>x.learner_id===l.id);
 return `<div class="list-row"><div><strong>${esc(l.name)}</strong><div class="muted tiny">${esc(l.student_code)} · ${record?'Queued: '+record.status:'No offline change'}</div></div><div class="actions">${button('Present',`offline-manual:${l.id}:present`,'soft')}${button('Absent',`offline-manual:${l.id}:absent`,'outline')}</div></div>`
 }).join('')}</div>`;
}
async function prepareSession(sid,pass){if(pass.length<10)throw Error('Use an offline passphrase at least 10 characters long');
 const d=await api(`/api/sessions/${sid}`);
 const res=await fetch(`/api/sessions/${sid}/qr.png`,{credentials:'same-origin'});if(!res.ok)throw Error('Unable to prepare QR image');
 const blob=await res.blob();const qrData=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result);r.onerror=()=>reject(r.error);r.readAsDataURL(blob)});
 const pack={session:d.session,roster:d.roster.map(l=>({id:l.id,name:l.name,student_code:l.student_code})),qrData,ops:[],savedAt:new Date().toISOString()};
 await saveDecryptedPack(pack,pass);state.unlocked={pack,pass};toast('Session encrypted and prepared for offline use');await render();
}
async function unlockPack(id,pass){const row=await getItem('packs',id);if(!row)throw Error('Offline session pack not found');const pack=await decryptPack(row,pass);if(pack.session.workspace_id!==state.wid)throw Error('Wrong workspace');state.unlocked={pack,pass};toast('Offline pack unlocked');await render()}
async function saveManualOffline(learner_id,status){if(!state.unlocked)throw Error('Unlock a session first');const {pack,pass}=state.unlocked;if(!pack.roster.some(l=>l.id===learner_id))throw Error('Unknown learner');pack.ops=pack.ops.filter(o=>o.learner_id!==learner_id);pack.ops.push({learner_id,status,note:'Captured offline',device_at:new Date().toISOString()});await saveDecryptedPack(pack,pass);toast('Change encrypted and saved locally');await render()}
async function syncManual(){if(!state.unlocked)throw Error('Unlock a prepared session first');if(!navigator.onLine)throw Error('Connect to the internet before synchronising');
 const {pack,pass}=state.unlocked;let okay=0;const failed=[];
 for(const item of pack.ops){try{await api(`/api/sessions/${pack.session.id}/manual`,{method:'POST',body:item});okay++}catch(e){failed.push({item,error:e.message})}}
 pack.ops=failed.map(x=>x.item);await saveDecryptedPack(pack,pass);
 toast(`${okay} manual change(s) sent; ${failed.length} need attention`,!!failed.length);if(failed.length)toast(failed[0].error,true);await render();
}
function extractQR(raw){const txt=String(raw||'').trim();if(txt.startsWith('AE2:'))return txt;
 try{const url=new URL(txt);if(url.origin!==location.origin)throw Error('QR link belongs to a different AttendEase deployment');const t=url.searchParams.get('qr');if(t?.startsWith('AE2:'))return t;}catch(e){if(e.message?.includes('different AttendEase'))throw e}
 throw Error('Not a valid AttendEase session QR challenge');
}
async function queueClaim(raw){const token=extractQR(raw);const pending={claim_id:crypto.randomUUID().replaceAll('-',''),token,device_at:new Date().toISOString(),owner:state.me?.user?.id||'unknown'};
 const all=await getAll('claims');if(all.some(q=>q.token===token&&q.owner===pending.owner))throw Error('This QR challenge is already saved for this account on this device');
 await storeItem('claims',pending);toast('QR claim saved locally. It is not yet official attendance.');
 if(navigator.onLine)await syncClaims();else if(state.page==='checkin')await render();
}
async function syncClaims(){if(!navigator.onLine||!state.me?.user?.id)return;
 const all=(await getAll('claims')).filter(x=>x.owner===state.me.user.id);if(!all.length)return;
 try{const data=await api('/api/checkins/batch',{method:'POST',body:{items:all.slice(0,50)}});
 for(const item of data.results){
   if(item.status==='accepted'||item.status==='review'){await removeItem('claims',item.id);toast(item.status==='accepted'?'Check-in accepted by server':'Claim received; needs authorised review',item.status==='review');}
   else if(item.status==='rejected'){toast(`Claim rejected: ${item.reason}`,true)}
 }
 if(all.length>50)setTimeout(syncClaims,700);
 }catch(e){console.warn('QR synchronisation deferred',e)}
 if(state.page==='checkin' || state.page==='offline')await render();
}
async function startCamera(){
 if(!('BarcodeDetector' in window)){throw Error('This browser has no built-in QR decoder. Use the phone’s native camera to open the QR link, or paste a QR token.');}
 const video=$('#scanner-video');if(!video)throw Error('Go to Check in first');
 state.scanStream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'}},audio:false});
 video.srcObject=state.scanStream;video.classList.remove('hide');await video.play();
 const scanner=new BarcodeDetector({formats:['qr_code']});
 state.scanTimer=setInterval(async()=>{try{if(video.readyState<2)return;const codes=await scanner.detect(video);if(codes.length){stopCamera();await queueClaim(codes[0].rawValue)}}catch(e){stopCamera();error(e)}},650);
}
function stopCamera(){if(state.scanTimer){clearInterval(state.scanTimer);state.scanTimer=null}if(state.scanStream){state.scanStream.getTracks().forEach(t=>t.stop());state.scanStream=null}const video=$('#scanner-video');if(video){video.srcObject=null;video.classList.add('hide')}}

async function openWorkspace(){
 openModal(`<h2>Create workspace</h2><p class="muted small">Individual educators can start immediately. Schools, universities and coaching institutions remain demo-only until independent verification (not available in this prototype).</p>
 <form data-form="new-workspace">${field('Workspace name','name','text','','required')}
 <div class="field"><label>Organisation type</label><select name="kind"><option value="educator">Independent educator</option><option value="school">School</option><option value="university">University / college</option><option value="coaching">Coaching institution</option></select></div>
 <button class="btn primary" type="submit">Create workspace</button></form>`);
}
async function openCreateClass(){
 openModal(`<h2>Create class</h2><p class="muted small">Teachers must belong to this workspace. Leave the optional teacher email blank to assign yourself for now.</p><form data-form="new-class">
 ${field('Class name','title','text','','required')}${field('Class code','code','text','','required')}${field('Teacher email (optional)','teacher_email','email')}
 <button class="btn primary" type="submit">Create class</button></form>`);
}
async function openCreateLearner(){
 const classes=await api(`/api/workspaces/${state.wid}/classes`);
 openModal(`<h2>Add learner</h2><p class="muted small">Accounts are optional. Linking requires an existing workspace member.</p><form data-form="new-learner">
 ${field('Full name','name','text','','required')}${field('Student code','student_code','text','','required')}
 ${field('Linked account email (optional)','linked_email','email')}
 <div class="field"><label>Enrol in class</label><select name="class_id">${classes.map(c=>`<option value="${esc(c.id)}" ${state.rosterClass===c.id?'selected':''}>${esc(c.title)}</option>`).join('')}</select></div>
 <button class="btn primary" type="submit">Add learner</button></form>`);
}
async function openCreateSession(prefill){
 const classes=await api(`/api/workspaces/${state.wid}/classes`);if(!classes.length)throw Error('Create or join a class first');
 openModal(`<h2>New attendance session</h2><p class="muted small">Create sessions while connected; prepare their QR and roster for offline teaching.</p><form data-form="new-session">
 <div class="field"><label>Class</label><select name="class_id" required>${classes.map(c=>`<option value="${esc(c.id)}" ${c.id===prefill?'selected':''}>${esc(c.title)}</option>`).join('')}</select></div>
 ${field('Session title','title','text','Attendance session','required')}${field('Duration in minutes','duration_min','number','60','required min="5" max="480"')}
 <button class="btn primary" type="submit">Create and open</button></form>`);
}
async function openCreateRole(){const data=state.rolesData;openModal(`<h2>Draft a custom role</h2><p class="muted small">A different Super Admin must approve publication. Critical permissions are intentionally protected.</p>
 <form data-form="new-role">${field('Role name','name','text','','required')}
 <div class="field"><label>Permissions</label><div class="checkbox-list">${data.permissions.map(p=>`<label><input type="checkbox" name="permission" value="${esc(p)}"> ${esc(p)}</label>`).join('')}</div></div>
 <button type="submit" class="btn primary">Submit draft</button></form>`)}
async function openRoleDetail(id){const d=state.rolesData;const r=d.roles.find(r=>r.id===id);if(!r)throw Error('Role not found');
 openModal(`<h2>${esc(r.name)} · v${r.version}</h2><p class="muted small">Permissions: ${esc(r.permissions.join(', ')||'none')}</p>
 <h3>Assign to a workspace member</h3><form data-form="assign-role"><input type="hidden" name="role_id" value="${esc(r.id)}">
 <div class="field"><label>Member</label><select name="user_id">${d.members.map(m=>`<option value="${esc(m.id)}">${esc(m.name)} (${esc(m.base_role)})</option>`).join('')}</select></div>
 <div class="field"><label>Class scope (optional)</label><input name="class_id" placeholder="Class ID; blank = workspace scope"></div>
 <button type="submit" class="btn primary">Assign scoped role</button></form>`);
}
async function openReviewAppeal(id){
 const a=(state.appeals||[]).find(x=>x.id===id);if(!a)throw Error('Appeal not found');
 openModal(`<h2>Review correction request</h2><p class="small muted">${esc(a.learner_name)} · ${esc(a.session_title)}</p>
 <p class="notice">${esc(a.reason)}</p><form data-form="review-appeal"><input type="hidden" name="appeal_id" value="${esc(id)}">
 <div class="field"><label>Decision</label><select name="decision"><option value="approved">Approve correction</option><option value="rejected">Reject request</option></select></div>
 <div class="field"><label>Corrected status if approved</label><select name="new_status"><option value="present">Present</option><option value="absent">Absent</option><option value="late">Late</option><option value="excused">Excused</option></select></div>
 <div class="field"><label>Decision rationale</label><textarea name="reason" required minlength="5" maxlength="400" rows="3"></textarea></div>
 <button type="submit" class="btn primary">Save audited decision</button></form>`);
}
async function openAppeal(sid){openModal(`<h2>Request attendance correction</h2><p class="muted small">The institution reviews the reason and available evidence.</p>
 <form data-form="appeal"><input name="session_id" type="hidden" value="${esc(sid)}"><div class="field"><label>What happened?</label><textarea name="reason" rows="5" required minlength="8" maxlength="1000" placeholder="Explain your attendance or technical issue"></textarea></div>
 <button type="submit" class="btn primary">Submit request</button></form>`)}
async function openBulkAbsent(sid){const d=state.currentSessionData;if(!d||d.session.id!==sid)throw Error('Open the session again');
 const pending=d.roster.filter(r=>!r.finalised&&!r.status);if(!pending.length)throw Error('No unconfirmed records to reconcile');
 openModal(`<h2>Finalise unresolved attendance</h2><p class="muted small">Select students after reviewing available evidence. This action is audited; disputed records must be handled separately.</p>
 <form data-form="bulk-absent"><input type="hidden" name="session_id" value="${esc(sid)}"><div class="checklist">
 ${pending.map(l=>`<label class="check"><input type="checkbox" name="learner" value="${esc(l.id)}"> <span><strong>${esc(l.name)}</strong><br><span class="muted tiny">${esc(l.student_code)}</span></span></label>`).join('')}</div>
 <div class="field" style="margin-top:17px"><label>Reason for finalisation</label><textarea name="note" rows="3" required maxlength="400" placeholder="Evidence reviewed / institutional policy"></textarea></div>
 <button type="submit" class="btn danger">Finalise selected as Absent</button></form>`)}

async function handleClick(evt){const b=evt.target.closest('[data-click]');if(!b)return;
 const click=b.dataset.click;const [action,arg,arg2,arg3]=click.split(':');
 try{
  if(action==='close-modal'){closeModal();return}
  if(action==='nav'){stopCamera();state.page=arg;state.selectedSession=null;await render();return}
  if(action==='refresh'){await render();return}
  if(action==='auth'){renderLogin(arg);return}
  if(action==='send-owner-email-code'){const email=$('[name=email]')?.value;const code=$('[name=code]')?.value;await api('/api/setup/email-code',{method:'POST',body:{email,code}});toast('Verification code requested. Check your email.');return}
  if(action==='demo'){$('[name=email]').value=arg;$('[name=password]').value='Demo123!';toast('Demo credentials filled. Select Sign in.');return}
  if(action==='logout'){
    stopCamera();if(navigator.onLine)await api('/api/auth/logout',{method:'POST'});
    state.me=null;state.unlocked=null;localStorage.removeItem('ae_snapshot');localStorage.removeItem('ae_workspace');renderLogin();return
  }
  if(action==='session'){await showSession(arg);return}
  if(action==='roster'){state.rosterClass=arg;state.page='learners';await render();return}
  if(action==='quick-session'){await openCreateSession(arg);return}
  if(action==='new-session'){await openCreateSession();return}
  if(action==='new-workspace'){await openWorkspace();return}
  if(action==='new-class'){await openCreateClass();return}
  if(action==='new-learner'){await openCreateLearner();return}
  if(action==='new-role'){await openCreateRole();return}
  if(action==='role-detail'){await openRoleDetail(arg);return}
  if(action==='publish'){
    if(!confirm('Publish this role version? Publication can affect existing users.'))return;
    await api(`/api/role-drafts/${arg}/publish`,{method:'POST'});toast('Role published');await render();return
  }
  if(action==='manual'){
    await api(`/api/sessions/${arg}/manual`,{method:'POST',body:{learner_id:arg2,status:arg3,note:'Teacher manual marking'}});
    toast('Attendance recorded');await showSession(arg);return
  }
  if(action==='bulk-absent'){await openBulkAbsent(arg);return}
  if(action==='copy-token'){
    if(state.currentSessionData?.session?.id!==arg)throw Error('Session must be open');
    await navigator.clipboard.writeText(state.currentSessionData.token);toast('QR challenge token copied');return
  }
  if(action==='appeal'){await openAppeal(arg);return}
  if(action==='review-appeal'){await openReviewAppeal(arg);return}
  if(action==='prepare'){
    state.preferredSession=arg;state.page='offline';await render();toast('Choose the session and enter a passphrase to prepare offline');return
  }
  if(action==='unlock'){
    const pass=prompt('Enter your offline encryption passphrase:');if(pass!==null)await unlockPack(arg,pass);return
  }
  if(action==='offline-manual'){await saveManualOffline(arg,arg2);return}
  if(action==='sync-manual'){await syncManual();return}
  if(action==='sync-claims'){await syncClaims();toast('Synchronisation attempt completed');return}
  if(action==='start-scan'){await startCamera();return}
  if(action==='stop-scan'){stopCamera();return}
 }catch(e){error(e)}
}
async function handleSubmit(evt){const form=evt.target.closest('form[data-form]');if(!form)return;evt.preventDefault();
 const name=form.dataset.form;const v=Object.fromEntries(new FormData(form).entries());
 const button=form.querySelector('[type=submit]');if(button)button.disabled=true;
 try{
  let result;
  if(name==='setup'){result=await api('/api/setup/activate',{method:'POST',body:v});state.setupRequired=false;toast('Account activated. Sign in with your new password.');renderLogin('login');return}
  if(name==='recover'){result=await api('/api/auth/password-reset/request',{method:'POST',body:v});toast(result.message);renderLogin('reset');const el=$('[name=email]');if(el)el.value=v.email;return}
  if(name==='reset'){result=await api('/api/auth/password-reset/confirm',{method:'POST',body:v});toast('Password updated. Sign in with your new password.');renderLogin('login');return}
  if(name==='login'){result=await api('/api/auth/login',{method:'POST',body:v});state.me=await api('/api/me');saveSnapshot();state.wid=state.me.workspaces[0]?.id;state.page='overview';toast('Signed in');await render();return}
  if(name==='register'){result=await api('/api/auth/register',{method:'POST',body:v});toast(result.message);renderLogin();return}
  if(name==='new-workspace'){result=await api('/api/workspaces',{method:'POST',body:v});state.me=await api('/api/me');saveSnapshot();state.wid=result.id;localStorage.setItem('ae_workspace',state.wid);state.page='overview';closeModal();toast(result.status==='demo'?'Demo-only institutional workspace created':'Educator workspace created');await render();return}
  if(name==='new-class'){await api(`/api/workspaces/${state.wid}/classes`,{method:'POST',body:v});closeModal();toast('Class created');state.page='classes';await render();return}
  if(name==='new-learner'){await api(`/api/workspaces/${state.wid}/learners`,{method:'POST',body:v});closeModal();toast('Learner added');state.page='learners';await render();return}
  if(name==='new-session'){result=await api(`/api/workspaces/${state.wid}/sessions`,{method:'POST',body:v});closeModal();toast('Session created');await showSession(result.id);return}
  if(name==='new-role'){v.permissions=[...form.querySelectorAll('input[name=permission]:checked')].map(x=>x.value);await api(`/api/workspaces/${state.wid}/roles/drafts`,{method:'POST',body:v});closeModal();toast('Role draft submitted for publication');await render();return}
  if(name==='assign-role'){await api(`/api/workspaces/${state.wid}/roles/assign`,{method:'POST',body:v});closeModal();toast('Role assigned');await render();return}
  if(name==='settings'){await api(`/api/workspaces/${state.wid}/settings`,{method:'POST',body:v});toast('Settings saved');await render();return}
  if(name==='review-appeal'){await api(`/api/appeals/${v.appeal_id}/review`,{method:'POST',body:{decision:v.decision,new_status:v.new_status,reason:v.reason}});closeModal();toast('Case reviewed');await render();return}
  if(name==='appeal'){await api('/api/appeals',{method:'POST',body:v});closeModal();toast('Correction request submitted');await render();return}
  if(name==='bulk-absent'){
     const ids=[...form.querySelectorAll('input[name=learner]:checked')].map(x=>x.value);
     if(!ids.length)throw Error('Select at least one learner');
     await api(`/api/sessions/${v.session_id}/reconcile`,{method:'POST',body:{items:ids.map(learner_id=>({learner_id,status:'absent'})),note:v.note}});
     closeModal();toast(`${ids.length} record(s) finalised`);await showSession(v.session_id);return
  }
  if(name==='checkin'){await queueClaim(v.token);form.reset();return}
  if(name==='prepare'){await prepareSession(v.sid,v.pass);return}
 }catch(e){error(e)}finally{if(button)button.disabled=false}
}
window.addEventListener('change',async evt=>{
 if(evt.target.id==='workspace-select'){
   stopCamera();state.wid=evt.target.value;state.page='overview';state.unlocked=null;
   localStorage.setItem('ae_workspace',state.wid);await render();
 }
 if(evt.target.id==='roster-class'){state.rosterClass=evt.target.value;await render()}
});
document.addEventListener('click',handleClick);
document.addEventListener('submit',handleSubmit);
boot().catch(error);
