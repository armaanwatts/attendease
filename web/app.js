/* AttendEase 2.0 interactive community prototype. No external JS runtime dependencies. */
'use strict';
const $ = (sel, root=document)=>root.querySelector(sel);
const $$ = (sel, root=document)=>[...root.querySelectorAll(sel)];
const esc = val=>String(val??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const when = value=>value?new Date(value).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}):'—';
const short = value=>value?new Date(value).toLocaleDateString(undefined,{month:'short',day:'numeric'}):'—';
const app=$('#app');
let state={publicDemo:false,signupsEnabled:false,setupRequired:false,emailEnabled:false,selfieEnabled:false,me:null,wid:null,page:'overview',workspace:null,selectedSession:null,unlocked:null,nav:null,scanTimer:null,scanStream:null,qrTimer:null,classId:null,calendarView:'day',selectedDay:null,timetableSlots:[],timetableToday:null};
const ROLES=['owner','admin','teacher'];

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
 let color=/present|accepted|published|verified|personal|approved/.test(str)?'green':/absent|rejected/.test(str)?'red':/unconfirmed|pending|review|demo|pilot|provisional|flagged|scheduled|late/.test(str)?'amber':'blue';
 return `<span class="pill ${color}">${esc(str.replaceAll('_',' '))}</span>`;
}
function memberRole(){return state.me?.workspaces?.find(w=>w.id===state.wid)?.base_role||'teacher'}
function isSuperadmin(){return state.me?.platform_role==='superadmin'}
function hasAdmin(){return ['owner','admin'].includes(memberRole())||isSuperadmin()}
function workspace(){return state.me?.workspaces?.find(w=>w.id===state.wid)}
function openModal(html){const m=document.createElement('div');m.className='modal-backdrop';m.innerHTML=`<div class="modal" role="dialog" aria-modal="true"><div class="actions right" style="justify-content:end"><button class="btn ghost" data-click="close-modal" aria-label="Close">✕</button></div>${html}</div>`;document.body.append(m);return m}
function closeModal(){document.querySelector('.modal-backdrop')?.remove()}
function button(label,click,extra=''){return `<button class="btn ${extra}" data-click="${esc(click)}">${label}</button>`}
function reviewSelfieImage(item){
  if(!item.photo_available)return notice('This selfie has expired or was deleted under the photo-retention policy. Use the manual attendance process if needed.','warn');
  // Image endpoint enforces teacher/class scope and sends private, no-store responses.
  return `<div class="center" style="margin:14px 0"><img src="/api/selfie-checkins/${encodeURIComponent(item.id)}/photo" alt="Private student check-in selfie" style="display:block;max-width:100%;max-height:52vh;object-fit:contain;margin:auto;border-radius:12px"></div>`;
}
function field(label,name,type='text',value='',extra=''){return `<div class="field"><label for="${esc(name)}">${esc(label)}</label><input id="${esc(name)}" name="${esc(name)}" type="${esc(type)}" value="${esc(value)}" ${extra}></div>`}
function markDirty(){/* Reserved for unsaved-form reminders. */}
function saveSnapshot(){localStorage.setItem('ae_snapshot',JSON.stringify(state.me))}

async function boot(){
 try{const status=await api('/api/health');state.publicDemo=Boolean(status.public_demo);state.signupsEnabled=Boolean(status.signups_enabled);state.selfieEnabled=Boolean(status.selfie_checkin_enabled)}catch{}
 try{const setup=await api('/api/setup/status');state.setupRequired=Boolean(setup.required);state.emailEnabled=Boolean(setup.email_enabled)}catch{}
 if(navigator.serviceWorker?.register){navigator.serviceWorker.register('/sw.js').catch(console.warn)}
 window.addEventListener('online',()=>{toast('Back online — synchronise teacher changes if needed');render();});
 window.addEventListener('offline',()=>{toast('Offline mode enabled');render()});
 const params=new URLSearchParams(location.search);
 const qr=params.get('qr');
 if(qr){sessionStorage.setItem('ae_incoming_qr',qr);history.replaceState(null,'','/');}
 try{const data=await api('/api/me');state.me=data;saveSnapshot();state.wid=localStorage.getItem('ae_workspace')||data.workspaces[0]?.id;}
 catch(e){if(!navigator.onLine){try{state.me=JSON.parse(localStorage.getItem('ae_snapshot')||'null');state.wid=localStorage.getItem('ae_workspace')}catch{}}}
 if(!state.me){renderLogin(state.setupRequired?'setup':'login');return}
 if(!dataWorkspace())state.wid=state.me.workspaces[0]?.id;
 if(state.wid)localStorage.setItem('ae_workspace',state.wid);
 // Students use /checkin directly without accounts. Historic QR claims stay archived.
 await render();
 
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
 const tabs=[['overview','⌂','My classes'],['reports','▥','Reports'],...(hasAdmin()?[['settings','⚙','Settings']]:[])];
 if(!['class-detail','simple-session','learners','classes'].includes(state.page) && !tabs.some(x=>x[0]===state.page))state.page='overview';
 app.innerHTML=`<div class="layout"><aside class="sidebar">
 <div class="brand"><img class="brand-symbol" src="/static/logo-mark.webp" alt=""/><div>AttendEase<div class="brand-sub">EDUCATION PLATFORM</div></div></div>
 <div class="side-menu" style="display:block"><div class="nav-caption">Workspace</div>${tabs.map(([id,icon,label])=>`<button class="nav-button ${state.page===id?'active':''}" data-click="nav:${id}"><span class="glyph">${icon}</span>${label}</button>`).join('')}</div>
 <div class="sidebar-footer"><div class="small"><span class="online-dot ${navigator.onLine?'':'off'}"></span>${navigator.onLine?'Connected':'Offline'}</div><p class="muted tiny" style="margin-top:10px">Your classroom. Your attendance. Your control.</p></div>
 </aside><main class="main"><header class="topbar"><div class="actions">
 <select id="workspace-select" class="top-select" aria-label="Choose workspace">${(state.me?.workspaces||[]).map(item=>`<option value="${esc(item.id)}" ${item.id===state.wid?'selected':''}>${esc(item.name)}</option>`).join('')}</select>
 ${(state.me?.workspaces||[]).length>1?'<button class="btn outline" data-click="switch-workspace" title="Switch to selected workspace">Switch</button>':''}
 ${state.publicDemo?'':'<button class="btn ghost" data-click="new-workspace" title="Create workspace" aria-label="Create workspace">＋</button>'} <span class="pill ${['demo','pilot'].includes(w?.status)?'amber':'green'} hide-mobile">${esc(w?.status||'')}</span></div>
 <div class="topbar-right"><span class="muted tiny hide-mobile">${esc(state.me?.user?.name||'Offline')}</span><div class="avatar">${esc((state.me?.user?.name||'U')[0].toUpperCase())}</div><button data-click="logout" class="btn ghost" title="Sign out">↪</button></div>
 </header><div class="page">${state.publicDemo?`<div class="demo-banner" role="note">ATTENDEASE 2.0 · SUBMISSION DEMO · Synthetic data only. Shared changes can reset.</div>`:''}<div id="content"></div></div></main></div>`;
 // Mobile nav overrides side-menu default inline block.
 if(matchMedia('(max-width:820px)').matches){$('.side-menu').style.display='flex'}
}
async function render(){
 if(state.qrTimer){clearInterval(state.qrTimer);state.qrTimer=null}
 if(!state.me){renderLogin();return}
 renderShell();const dest=$('#content');
 if(!navigator.onLine && !['offline','overview'].includes(state.page)){
    dest.innerHTML=heading('Offline mode',"You're offline",'Encrypted teacher rosters and manual marking remain available.')+
      notice('Online dashboards and reports need connectivity. Choose Offline from the navigation.','warn')+`<p>${button('Go to offline workspace','nav:offline','primary')}</p>`;return;
 }
 dest.innerHTML=`<div class="boot" style="padding:90px 0">Loading ${esc(state.page)}…</div>`;
 try{
  if(state.page==='overview')await pageOverview(dest);
  else if(state.page==='class-detail')await pageClassDetail(dest);
  else if(state.page==='simple-session')await pageSimpleSession(dest);
  else if(state.page==='classes')await pageClasses(dest);
  else if(state.page==='sessions')await pageSessions(dest);
  else if(state.page==='learners')await pageLearners(dest);
  else if(state.page==='reports')await pageReports(dest);
  else if(state.page==='roles')await pageRoles(dest);
  else if(state.page==='approvals')await pageSuperadminApprovals(dest);
  else if(state.page==='settings')await pageSettings(dest);
  else if(state.page==='offline')await pageOffline(dest);
 }catch(e){dest.innerHTML=heading('Something went wrong','Unable to load this view')+notice(e.message,'danger')+`<p>${button('Try again','refresh','primary')}</p>`;}
}
async function pageOverview(dest){
 const [classes,d,schedule,sessions]=await Promise.all([
  api(`/api/workspaces/${state.wid}/classes`),
  api(`/api/workspaces/${state.wid}/overview`),
  api(`/api/workspaces/${state.wid}/timetable`),
  api(`/api/workspaces/${state.wid}/sessions`)
 ]);
 state.workspace=d.workspace;state.timetableSlots=schedule.slots;state.timetableToday=schedule.today;state.teacherClasses=classes;
 const ownClasses=classes.filter(c=>c.teacher_id===state.me.user.id);
 const classMap=Object.fromEntries(ownClasses.map(c=>[c.id,c]));
 const day=state.selectedDay||schedule.today;state.selectedDay=day;
 const center=dateFromISO(day),view=state.calendarView;
 const dates=timetableDates(center,view);
 const slots=classTimetableDay(schedule.slots,day);
 // Keep existing dated attendance sessions visible even without a weekly slot.
 const unslotted=sessions.filter(s=>classMap[s.class_id] && localDay(s.starts_at)===day && !slots.some(t=>t.class_id===s.class_id));
 const controls=['day','week','month'].map(m=>`<button class="btn ${view===m?'primary':'outline'}" data-click="calendar-view:${m}">${m[0].toUpperCase()+m.slice(1)}</button>`).join('');
 dest.innerHTML=heading('TEACHER TIMETABLE',`My classes · ${center.toLocaleDateString(undefined,{weekday:'long',month:'short',day:'numeric'})}`,'The lessons you teach on the selected day, arranged by time.')+
 `<p class="muted small" role="status">Current workspace: <strong>${esc(d.workspace.name)}</strong></p>`+
 (d.workspace.status==='pilot'?notice('Pilot workspace · Use authorised data only. Student selfie collection requires university approval and a verified email sender.','warn'):'')+
 `<div class="section-head"><h2>Teaching timetable</h2><div class="actions">${button('Manage batches','nav:classes','outline')}${button('+ Add weekly lesson','new-timetable-slot','primary')}</div></div>`+
 `<div class="section-head"><div class="actions">${button('←','calendar-shift:-1','outline')}${button('Today','calendar-today','outline')}${button('→','calendar-shift:1','outline')}${controls}</div></div>`+
 `<div class="calendar-strip ${view==='month'?'calendar-month':''}">${dates.map(d=>{const ds=dateISO(d),count=classTimetableDay(schedule.slots,ds).length;return `<button class="day-tile ${ds===day?'active':''}" data-click="select-date:${ds}"><span>${d.toLocaleDateString(undefined,{weekday:'short'})}</span><strong>${d.getDate()}</strong><small>${count?`${count} class${count>1?'es':''}`:'—'}</small></button>`}).join('')}</div>`+
 `<div class="section-head"><h2>${slots.length} ${slots.length===1?'lesson':'lessons'} scheduled</h2><span class="pill blue">${esc(schedule.timezone)}</span></div>`+
 `<div class="card timetable-list">${slots.map(s=>{const lessonSessions=classDayList(sessions,day).filter(x=>x.class_id===s.class_id);return `<div class="timetable-lesson"><div class="timetable-lesson-time"><strong>${esc(s.start_local)}</strong><span>${esc(s.end_local)}</span></div><div class="timetable-lesson-info"><div class="strong">${esc(s.class_title)}</div><p class="muted small">${esc(s.class_code)}${s.room?' · '+esc(s.room):''}</p><div class="actions">${button('Open class',`view-class-day:${s.class_id}`,'outline')}${lessonSessions.length?button('Attendance',`simple-session:${lessonSessions[0].id}`,'primary'):button('Set attendance time',`timetable-attendance:${s.id}`,'primary')}</div></div></div>`}).join('')||empty('No classes on this day','Add a weekly lesson once and it will appear automatically on the right day every week.')}</div>`+
 (unslotted.length?`<div class="section-head"><h2>Other attendance sessions</h2></div><div class="card">${unslotted.map(s=>rowCard('◷',s.class_title,`${new Date(s.starts_at).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'})} · ${esc(s.title)}`,pill(s.state),`simple-session:${s.id}`)).join('')}</div>`:'')+
 (!ownClasses.length?`<div class="card">${notice('No batches are assigned to you in this workspace. Workspaces have separate batches and attendance. Create a batch here or ask the administrator to assign one.','warn')}${button('+ Create batch','new-class','primary')}</div>`:'');
}
function timetableDates(center,view){
 if(view==='day')return [new Date(center)];
 if(view==='week'){const monday=new Date(center);monday.setDate(monday.getDate()-(monday.getDay()+6)%7);return Array.from({length:7},(_,i)=>{const d=new Date(monday);d.setDate(d.getDate()+i);return d})}
 return Array.from({length:new Date(center.getFullYear(),center.getMonth()+1,0).getDate()},(_,i)=>new Date(center.getFullYear(),center.getMonth(),i+1));
}
function classTimetableDay(slots,day){const weekday=(dateFromISO(day).getDay()+6)%7;return slots.filter(s=>Number(s.weekday)===weekday).sort((a,b)=>a.start_local.localeCompare(b.start_local))}
function openNewTimetableSlot(){
 const classes=(state.teacherClasses||[]).filter(c=>c.teacher_id===state.me.user.id);
 if(!classes.length)throw Error('Create or assign a teaching class before adding weekly lessons');
 const selected=(dateFromISO(state.selectedDay||state.timetableToday||dateISO(new Date())).getDay()+6)%7;
 openModal(`<h2>Add a weekly lesson</h2><p class="muted small">Choose the class, weekday and teaching time. It will appear in your timetable every week.</p><form data-form="new-timetable-slot">
 <div class="field"><label>Class</label><select name="class_id" required>${classes.map(c=>`<option value="${esc(c.id)}" ${c.id===state.classId?'selected':''}>${esc(c.title)} (${esc(c.code)})</option>`).join('')}</select></div>
 <div class="field"><label>Day of week</label><select name="weekday">${['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'].map((d,i)=>`<option value="${i}" ${i===selected?'selected':''}>${d}</option>`).join('')}</select></div>
 ${field('Class starts','start_local','time','09:00','required')}${field('Class ends','end_local','time','10:00','required')}${field('Room (optional)','room','text','','maxlength="80"')}
 <button class="btn primary">Save weekly lesson</button></form>`);
}
const dateISO=d=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
const dateFromISO=s=>{const [y,m,d]=s.split('-').map(Number);return new Date(y,m-1,d)};
const localDay=s=>dateISO(new Date(s));
function classDayList(sessions,day){return sessions.filter(s=>localDay(s.starts_at)===day).sort((a,b)=>a.starts_at.localeCompare(b.starts_at))}
async function pageClassDetail(dest){
 const classes=await api(`/api/workspaces/${state.wid}/classes`),cls=classes.find(c=>c.id===state.classId);
 if(!cls){state.page='overview';await pageOverview(dest);return}
 const [sessions,schedule]=await Promise.all([api(`/api/workspaces/${state.wid}/sessions?class_id=${encodeURIComponent(cls.id)}`),api(`/api/workspaces/${state.wid}/timetable`)]);
 const day=state.selectedDay||dateISO(new Date());state.selectedDay=day;
 const center=dateFromISO(day),view=state.calendarView;
 let dates=[];
 if(view==='day')dates=[new Date(center)];
 else if(view==='week'){const monday=new Date(center);monday.setDate(monday.getDate()-(monday.getDay()+6)%7);dates=Array.from({length:7},(_,i)=>{const x=new Date(monday);x.setDate(x.getDate()+i);return x})}
 else {const year=center.getFullYear(),month=center.getMonth(),days=new Date(year,month+1,0).getDate();dates=Array.from({length:days},(_,i)=>new Date(year,month,i+1))}
 const sessionsToday=classDayList(sessions,day);
 const lessonSlots=classTimetableDay(schedule.slots,day).filter(s=>s.class_id===cls.id);
 state.timetableSlots=schedule.slots;state.timetableToday=schedule.today;
 const controls=['day','week','month'].map(m=>`<button class="btn ${view===m?'primary':'outline'}" data-click="calendar-view:${m}">${m[0].toUpperCase()+m.slice(1)}</button>`).join('');
 dest.innerHTML=`<div class="eyebrow"><button class="btn ghost" data-click="nav:overview">← My classes</button></div>`+
 heading(esc(cls.code),cls.title,'Select a date, choose attendance start and stop times, then display the live QR on your classroom projector.')+
 `<div class="actions">${button('Class roster',`roster:${cls.id}`,'outline')}${button('+ Schedule attendance','schedule-attendance','primary')}</div>`+
 `<div class="section-head"><h2>Timetable</h2><div class="actions">${button("←","calendar-shift:-1","outline")}${button("Today","calendar-today","outline")}${button("→","calendar-shift:1","outline")}${controls}</div></div>`+
 `<div class="calendar-strip ${view==='month'?'calendar-month':''}">${dates.map(d=>{const ds=dateISO(d),count=classTimetableDay(schedule.slots,ds).filter(x=>x.class_id===cls.id).length;return `<button class="day-tile ${ds===day?'active':''}" data-click="select-date:${ds}"><span>${d.toLocaleDateString(undefined,{weekday:'short'})}</span><strong>${d.getDate()}</strong>${count?`<small>${count} session${count>1?'s':''}</small>`:'<small>—</small>'}</button>`}).join('')}</div>`+
 `<div class="section-head"><h2>${center.toLocaleDateString(undefined,{weekday:'long',month:'long',day:'numeric'})}</h2>${button('+ Set attendance time','schedule-attendance','primary')}</div>`+
 `<div class="card">${lessonSlots.map(slot=>`<div class="list-row"><div><strong>${esc(slot.start_local)}–${esc(slot.end_local)}</strong><p class="muted small">${esc(slot.room||'Weekly lesson')}</p></div><div class="actions">${button('Set attendance time',`timetable-attendance:${slot.id}`,'primary')}${button('Remove slot',`remove-timetable-slot:${slot.id}`,'outline')}</div></div>`).join('')||empty('No weekly class on this day','Add a teaching slot from My classes to populate your timetable.')}</div>`+
 `<div class="section-head"><h2>Attendance windows</h2></div><div class="card">${sessionsToday.map(s=>`<div class="list-row"><div><strong>${esc(s.title)}</strong><p class="muted small">${new Date(s.starts_at).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'})} – ${new Date(s.ends_at).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'})}</p></div><div class="actions">${pill(new Date()<new Date(s.starts_at)?'scheduled':new Date()>new Date(s.ends_at)?'ended':'active')}${button('Open',`simple-session:${s.id}`,'outline')}${button('Delete',`delete-attendance-session:${s.id}`,'danger')}</div></div>`).join('')||empty('No attendance scheduled','Create a session using the selected date and your preferred time window.')}</div>`;
}
async function pageSimpleSession(dest){
 const sid=state.selectedSession;if(!sid){state.page='overview';await pageOverview(dest);return}
 const [d,p]=await Promise.all([api(`/api/sessions/${sid}`),api(`/api/sessions/${sid}/projector-status`)]);
 const s=d.session,now=Date.now(),active=['open','scheduled'].includes(s.state)&&now>=Date.parse(s.starts_at)&&now<=Date.parse(s.ends_at);
 const selfieQueue=await api(`/api/sessions/${sid}/selfie-checkins`);
 const submittedLearners=new Set((selfieQueue.items||[]).map(item=>item.learner_id));
 const needsAssistance=d.roster.filter(l=>!submittedLearners.has(l.id)&&!l.finalised&&!['present','absent','late','excused'].includes(l.status));
 dest.innerHTML=`<div class="eyebrow">${button('← Timetable','back-class','ghost')}</div>`+
 heading('ATTENDANCE',s.title,`${when(s.starts_at)} – ${new Date(s.ends_at).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'})}`)+
 `<div class="grid three" style="margin-top:22px">${statCard(p.total,'Students enrolled','♙')}${statCard(p.checked_in,'QR + OTP + selfie submitted','✓')}${statCard(p.flagged,'Needs teacher attention','!')}</div>`+
 `<div class="actions" style="margin:14px 0">${button('Delete attendance session',`delete-attendance-session:${sid}`,'danger')}</div>`+
 `<div class="card" style="margin-top:16px"><h2>${active?'Attendance is open':now<Date.parse(s.starts_at)?'Attendance not started':'Attendance closed'}</h2>`+
 `<p class="muted small">Students must verify the code sent to their uniquely assigned email before their camera opens. Only aggregate numbers appear on the projector.</p>`+
 `${active&&p.qr_available?`<div class="center" style="margin:18px 0"><img id="session-inline-qr" class="qr-img" alt="Rotating attendance QR for this session" src="/api/sessions/${encodeURIComponent(sid)}/student-qr.png?v=${Math.floor(Date.now()/30000)}"><p id="session-inline-qr-clock" class="muted small">QR rotates every 30 seconds</p></div><div class="actions" style="justify-content:center;margin:12px 0">${button("Stop Attendance",`stop-attendance:${sid}`,"danger")}</div>`+button(p.enabled?'Display live QR on projector':'Preview rotating QR on projector',`projector:${sid}`,'primary'):notice('The QR becomes available during the scheduled start and stop times.','warn')}`+
 `${active&&!p.enabled?notice(!p.email_configured?'QR preview only: Resend email delivery is not configured. Students cannot complete a check-in.':'QR preview only: student check-in and selfie collection are disabled. No attendance will be recorded by scanning this code.','warn'):''}`+
  `</div><div class="section-head"><h2>Students needing teacher assistance</h2><span class="pill amber">${needsAssistance.length} without a submission</span></div><div class="card"><p class="muted small">These students have no selfie submission or attendance decision. They may have experienced an OTP, camera or connectivity problem. Verify their attendance in person; a missing submission is not automatically an absence.</p>${needsAssistance.map(l=>`<div class="list-row"><div><strong>${esc(l.name)}</strong><p class="small muted">${esc(l.student_code)} · Not submitted</p></div><div class="actions">${button('Present',`manual:${sid}:${l.id}:present`,'soft')}${button('Late',`manual:${sid}:${l.id}:late`,'outline')}${button('Absent',`manual:${sid}:${l.id}:absent`,'outline')}${button('Leave',`manual:${sid}:${l.id}:excused`,'outline')}</div></div>`).join('')||empty('No unresolved missing submissions','All enrolled students have submitted a selfie or received an attendance decision.')}</div><div class="section-head"><h2>Submitted selfies</h2></div><div class="card">${selfieQueue.items.map(v=>`<div class="list-row"><div><strong>${esc(v.name)}</strong><p class="small muted">${esc(v.student_code)} · ${when(v.created_at)} · ${v.photo_available?'Photo available':'Photo expired/deleted'}</p></div><div class="actions">${pill(v.status)}${v.photo_available?button('View photo',`selfie-photo:${v.id}`,'outline'):''}${!['confirmed','rejected'].includes(v.status)?button('Review',`simple-review:${v.id}`,'primary'):''}</div></div>`).join('')||empty('No submissions yet','Once students verify their email and take a selfie, submitted check-ins will appear here.')}</div>`;
 if(active&&p.qr_available){
  let last=-1;
  const updateInlineQr=()=>{
   const img=$('#session-inline-qr'),clock=$('#session-inline-qr-clock');
   if(!img||!clock||Date.now()>Date.parse(s.ends_at)){if(img)img.hidden=true;if(clock)clock.textContent='Attendance window has ended';clearInterval(state.qrTimer);state.qrTimer=null;return;}
   const slot=Math.floor(Date.now()/30000);
   if(slot!==last){last=slot;img.src='/api/sessions/'+encodeURIComponent(sid)+'/student-qr.png?v='+slot;}
   clock.textContent=(p.enabled?'Live QR':'Preview QR · check-in disabled')+' · refreshes in '+(30-Math.floor(Date.now()/1000)%30)+'s';
  };
  if(state.qrTimer)clearInterval(state.qrTimer);
  state.qrTimer=setInterval(updateInlineQr,1000);updateInlineQr();
 }
} 
function openScheduleAttendance(slot=null){
 if(!state.classId)throw Error('Choose a class first');const date=state.selectedDay||dateISO(new Date());
 const start=slot?.start_local||'09:00';const end=slot?.end_local||'09:15';
 openModal(`<h2>Schedule attendance</h2><p class="muted small">Choose when students may scan your live QR. It stops automatically at the end time.</p><form data-form="schedule-attendance"><input type="hidden" name="class_id" value="${esc(state.classId)}">${field('Date','date','date',date,'required')}${field('Start time','start_time','time',start,'required')}${field('Stop time','end_time','time',end,'required')}${field('Session name','title','text','Class attendance','required')}<button class="btn primary">Create attendance window</button></form>`);
}
function statCard(v,label,icon){return `<div class="card"><div class="badge-circle">${icon}</div><div class="stat">${esc(v)}</div><div class="small muted">${esc(label)}</div></div>`}
function rowCard(icon,title,desc,right='',action=''){
 return `<div class="list-row"><div class="actions"><span class="badge-circle">${icon}</span><div><div class="strong small">${esc(title)}</div><div class="muted tiny" style="margin-top:4px">${esc(desc)}</div></div></div><div class="actions">${right} ${action?`<button data-click="${esc(action)}" class="btn outline">Open →</button>`:''}</div></div>`;
}
async function pageClasses(dest){
 const classes=await api(`/api/workspaces/${state.wid}/classes`);
 dest.innerHTML=heading('Academics','Classes & subjects','Everything starts with a class roster and assigned educator.')+
 `<div class="section-head"><h2>My classes <span class="pill">${classes.length}</span></h2>${button('+ New class','new-class','primary')}</div>
 <div class="grid two">${classes.map(c=>`<div class="card"><div class="actions" style="justify-content:space-between"><span class="logo-badge">${esc(c.code)}</span><span class="pill blue">Class</span></div><h2 style="margin:18px 0 7px">${esc(c.title)}</h2><div class="muted small">Teacher: ${esc(c.teacher_name||'Unassigned')}</div><div class="line"></div><div class="actions">${button('View roster',`roster:${c.id}`,'outline')}${button('Start session',`quick-session:${c.id}`,'primary')}</div></div>`).join('')||empty('No classes yet','Ask your administrator to create a class.')}</div>`;
}
async function pageLearners(dest,clsId){
 const available=await api(`/api/workspaces/${state.wid}/classes`);
 const cid=clsId||state.rosterClass||available[0]?.id;state.rosterClass=cid;
 if(!cid){dest.innerHTML=heading('Class roster','No classes yet');return}
 const roster=await api(`/api/workspaces/${state.wid}/learners?class_id=${encodeURIComponent(cid)}`);
 const assigned=roster.filter(l=>l.registered_email).length;
 dest.innerHTML=heading('CLASS ROSTER','Allowed verification emails','Only teacher-assigned emails can receive attendance OTPs. Students cannot choose or change where a code is sent.')+
 `<div class="section-head"><h2>${esc(available.find(c=>c.id===cid)?.title||'Class')}</h2><div class="actions">${button('Import allowed emails','import-allowed-emails','outline')}${button('+ Add student','new-learner','primary')}</div></div>`+
 `<p class="muted small">${assigned} of ${roster.length} students have an assigned email. Import Student ID + Email pairs in bulk, or edit individual students below. OTP proves mailbox access, not physical presence.</p>`+
 `<div class="card">${roster.map(l=>`<div class="list-row"><div><strong>${esc(l.name)}</strong><p class="muted small">${esc(l.student_code)} · ${esc(l.registered_email||'Email not yet assigned')}</p></div>${button(l.registered_email?'Edit email':'Assign email',`edit-email:${l.id}`,'outline')}</div>`).join('')||empty('No students yet','Add students to the roster first, then assign emails allowed to receive codes.')}</div>`+
 `<p>${button('← Back to timetable','back-class','outline')}</p>`;
}
async function pageSessions(dest){
 const sessions=await api(`/api/workspaces/${state.wid}/sessions`);
 dest.innerHTML=heading('Daily operations','Attendance sessions','Start, monitor and reconcile attendance from one workspace.')+
 `<div class="section-head"><h2>All sessions <span class="pill">${sessions.length}</span></h2>${button('+ New session','new-session','primary')}</div>`+
 `<div class="card">${sessions.map(s=>rowCard('▣',s.title,s.class_title+' · '+when(s.starts_at),pill(s.state),`session:${s.id}`)).join('')||empty('No sessions','Create your first attendance session.')}</div>`;
}
async function showSession(sid){
 if(state.qrTimer){clearInterval(state.qrTimer);state.qrTimer=null}
 state.selectedSession=sid;state.page='sessions';renderShell();const dest=$('#content');
 dest.innerHTML='<div class="boot">Loading session…</div>';
 try{
 const [d, queue]=await Promise.all([api(`/api/sessions/${sid}`),api(`/api/sessions/${sid}/selfie-checkins`)]);
 const s=d.session;state.currentSessionData=d;
 const confirmed=d.roster.filter(r=>['present','absent','late','excused'].includes(r.status));
 const unconfirmed=d.roster.length-confirmed.length;
 const isOpen=['open','scheduled'].includes(s.state) && new Date(s.starts_at)<=new Date() && new Date(s.ends_at)>new Date();
 const qrUrl=`/api/sessions/${encodeURIComponent(sid)}/student-qr.png`;
 const queueList=queue.items||[];
 const selfieLearners=new Set(queueList.map(item=>item.learner_id));
 const missingSubmissions=d.roster.filter(l=>!selfieLearners.has(l.id)&&!l.finalised&&!['present','absent','late','excused'].includes(l.status));
 dest.innerHTML=`<div class="eyebrow">Teacher dashboard / Attendance</div>
 <div class="actions" style="justify-content:space-between;align-items:start"><div><h1>${esc(s.title)}</h1><p class="lead">${when(s.starts_at)} – ${when(s.ends_at)} · ${esc(s.state)}</p></div>${button('← All sessions','nav:sessions','outline')}</div>
 <div class="grid three">${statCard(d.roster.length,'Enrolled','♙')}${statCard(queue.provisional,'Selfies submitted','◎')}${statCard(queue.flagged,'Flagged for review','⚑')}</div>
 <div class="grid two" style="margin-top:20px">
 <div class="card"><h2>Rotating classroom QR</h2><p class="muted small">Students scan, enter their registered ID and take a live camera selfie. No account or student workspace is needed.</p>
  ${isOpen?`<img class="qr-img" id="student-live-qr" src="${qrUrl}?v=${Math.floor(Date.now()/30000)}" alt="Rotating classroom QR"><p class="small muted center" id="qr-clock">${state.selfieEnabled?'QR refreshes every 30 seconds':'QR preview · refreshes every 30 seconds'}</p>${!state.selfieEnabled?notice('Preview only. Student check-ins are disabled, so scanning does not mark attendance.','warn'):''}`:notice('QR becomes available while this session is within its scheduled time.','warn')}
 <p class="muted tiny center">Scanning is only the first step. A selfie submission is provisional, not proof of classroom presence.</p>${isOpen?`<div class="actions" style="justify-content:center;margin-top:14px">${button("Stop Attendance",`stop-attendance:${sid}`,"danger")}</div>`:""}</div>
 <div class="card"><h2>Teacher controls</h2>
 ${notice('New valid selfies are accepted provisionally. Flagged submissions require review; attendance is not auto-finalised.','warn')}
 <p class="muted small">Selfies are private, encrypted, and removed after a short retention period. Offer teacher-assisted attendance when a student cannot submit a selfie.</p>
 <div class="actions">${button('Finalise valid submissions',`finalize-selfies:${sid}`,'primary')}${button('Review outstanding absences',`bulk-absent:${sid}`,'outline')}</div>
 <p class="tiny muted">Finalise valid submissions after the session ends. Flagged cases stay unresolved until reviewed.</p></div></div>
 <div class="section-head"><h2>Selfie review queue</h2><span class="pill amber">${queue.flagged} flagged</span></div>
 <div class="card">${queueList.length?queueList.map(x=>`<div class="list-row"><div><strong>${esc(x.name)}</strong><div class="muted tiny">${esc(x.student_code)} · ${when(x.created_at)} · ${x.photo_available?'Private selfie available':'Selfie expired/deleted'}</div></div><div class="actions">${pill(x.status)}${x.photo_available?button('View selfie',`selfie-photo:${x.id}`,'outline'):''}${!['confirmed','rejected'].includes(x.status)?button('Review',`selfie-review:${x.id}`,'soft'):''}</div></div>`).join(''):empty('No selfie submissions','Students appear here after scanning the rotating QR and submitting their camera selfie.')}</div>
 <div class="section-head"><h2>Could not submit attendance</h2><span class="pill amber">${missingSubmissions.length} need follow-up</span></div>
 <div class="card"><p class="muted small">All enrolled students with no selfie submission or attendance decision appear here. Check with the student before marking. Missing submissions are not automatically marked absent.</p>
 ${missingSubmissions.map(l=>`<div class="list-row"><div><strong>${esc(l.name)}</strong><div class="tiny muted">${esc(l.student_code)} · Not submitted · Needs teacher assistance</div></div><div class="actions">${button('Present',`manual:${sid}:${l.id}:present`,'soft')}${button('Late',`manual:${sid}:${l.id}:late`,'outline')}${button('Absent',`manual:${sid}:${l.id}:absent`,'outline')}${button('Leave',`manual:${sid}:${l.id}:excused`,'outline')}</div></div>`).join('')||empty('No students awaiting assistance','All enrolled students have submitted a selfie or received an attendance decision.')}</div>
 <div class="section-head"><h2>Class roster</h2><span class="pill">${d.roster.length} learners</span></div>
 <div class="table-wrap"><table><thead><tr><th>Student</th><th>Student ID</th><th>Attendance</th><th>Teacher action</th></tr></thead><tbody>${d.roster.map(l=>`<tr><td><strong>${esc(l.name)}</strong></td><td>${esc(l.student_code)}</td><td>${pill(l.status||'unconfirmed')}</td><td><div class="actions">${l.finalised?(hasAdmin()?`<button class="btn outline" data-click="attendance-amend:${sid}:${l.id}">Correct</button>`:'<span class="tiny muted">Finalised</span>'):`<button class="btn soft" data-click="manual:${sid}:${l.id}:present">Present</button><button class="btn outline" data-click="manual:${sid}:${l.id}:absent">Absent</button><button class="btn outline" data-click="manual:${sid}:${l.id}:late">Late</button><button class="btn outline" data-click="manual:${sid}:${l.id}:excused">Leave</button>`}</div></td></tr>`).join('')}</tbody></table></div>
 <p class="tiny muted">${confirmed.length} recorded attendance outcomes · ${unconfirmed} unresolved. QR/selfie submission alone never proves physical presence.</p>`;
 if(isOpen){const stamp=()=>{const img=$('#student-live-qr');if(!img){clearInterval(state.qrTimer);state.qrTimer=null;return}const slot=Math.floor(Date.now()/30000);img.src=qrUrl+'?v='+slot;const caption=$('#qr-clock');if(caption)caption.textContent='QR refreshes every 30 seconds · '+(30-Math.floor(Date.now()/1000)%30)+'s remaining';};let lastSlot=Math.floor(Date.now()/30000);state.qrTimer=setInterval(()=>{if(!$('#student-live-qr')){clearInterval(state.qrTimer);state.qrTimer=null;return}const next=Math.floor(Date.now()/30000);if(next!==lastSlot){lastSlot=next;stamp()}},1000)}
 }catch(e){dest.innerHTML=heading('Error','Session unavailable')+notice(e.message,'danger')}
}
async function pageReports(dest){
 const s=await api(`/api/workspaces/${state.wid}/sessions`);
 dest.innerHTML=heading('Insights & exports','Attendance reports','Audit-friendly records with explicit unresolved attendance.')+
 `<div class="grid three">${statCard(s.length,'Sessions in view','▣')}${statCard(s.filter(s=>new Date(s.ends_at)<new Date()).length,'Completed sessions','✓')}${statCard(s.filter(s=>new Date(s.ends_at)>new Date()).length,'Upcoming / active','◷')}</div>
 <div class="section-head"><h2>Export</h2></div><div class="card"><h3>Attendance CSV</h3><p class="muted small">Contains accessible classes, sessions, learners, status and source. Unconfirmed records remain visible.</p><a class="btn primary" href="/api/workspaces/${encodeURIComponent(state.wid)}/reports.csv">↓ Export CSV</a></div>
 <div class="section-head"><h2>Data integrity</h2></div>${notice('Reports represent recorded attendance outcomes, not independently verified physical presence. Student percentage ranges are provisional until all required sessions are reconciled.','warn')}`;
}
async function pageSuperadminApprovals(dest){
 if(!isSuperadmin())throw Error('Platform Super Admin privileges required');
 const pending=await api(`/api/workspaces/${state.wid}/admin/approvals`);
 state.appeals=pending.appeals;
 const drafts=pending.role_drafts, appeals=pending.appeals, selfies=pending.selfie_checkins;
 dest.innerHTML=heading('Platform Super Admin','Approval centre','Approve internal changes without a second approver. Each decision is logged and only applies to your current workspace.')+
 `<div class="grid three">${statCard(drafts.length,'Role drafts','♧')}${statCard(appeals.length,'Open corrections','⚖')}${statCard(selfies.filter(s=>s.status==='flagged').length,'Flagged selfies','⚑')}</div>`+
 `<div class="section-head"><h2>Role drafts</h2></div><div class="card">${drafts.map(d=>`<div class="list-row"><div><strong>${esc(d.name)}</strong><div class="muted tiny">${esc(d.author)} · ${when(d.created_at)}</div></div>${button('Publish',`publish:${d.id}`,'primary')}</div>`).join('')||empty('No pending role drafts')}</div>`+
 `<div class="section-head"><h2>Attendance corrections</h2></div><div class="card">${appeals.map(a=>`<div class="list-row"><div><strong>${esc(a.learner_name)} · ${esc(a.session_title)}</strong><div class="muted tiny">${esc(a.reason)}</div></div>${button('Review',`review-appeal:${a.id}`,'primary')}</div>`).join('')||empty('No open correction requests')}</div>`+
 `<div class="section-head"><h2>Student selfie submissions</h2></div><div class="card">${selfies.map(item=>`<div class="list-row"><div><strong>${esc(item.learner_name)} · ${esc(item.session_title)}</strong><div class="muted tiny">${esc(item.student_code)} · ${esc(item.status)} · ${when(item.created_at)}</div></div>${button('Open session',`session:${item.session_id}`,'outline')}</div>`).join('')||empty('No submissions awaiting review')}</div>`+
 `<p class="notice warn" style="margin-top:20px">Super Admin may approve app workflows, but cannot waive student selfie consent, independent university authorisation, retention policy or session timing. Flagged selfies must be checked individually before confirmation.</p>`;
}
async function pageRoles(dest){
 const data=await api(`/api/workspaces/${state.wid}/roles`);
 const members=await api(`/api/workspaces/${state.wid}/members`);
 const drafts=data.drafts.map(d=>({...d,permissions:JSON.parse(d.permissions)}));
 state.rolesData={...data,drafts,members};
 dest.innerHTML=heading('Governance','Custom roles & permissions','Platform Super Admins can publish any draft in their member workspaces, including their own, with audit logging.')+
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
 const teacherData=isSuperadmin()?{
   members:await api(`/api/workspaces/${state.wid}/members`),
   invitations:await api(`/api/workspaces/${state.wid}/teacher-invitations`),
   classes:await api(`/api/workspaces/${state.wid}/classes`)
 }:null;
 const teachers=(teacherData?.members||[]).filter(m=>m.base_role==='teacher'&&m.active);
 dest.innerHTML=heading('Institution controls','Workspace settings','Govern attendance deadlines and inspect administrative changes.')+
 `<div class="grid two"><div class="card"><h2>Attendance policy</h2><form data-form="settings">
 ${field('QR synchronisation grace (hours)','grace_hours','number',w.grace_hours,'min="1" max="72"')}
 ${field('Reconciliation deadline (hours)','reconciliation_hours','number',w.reconciliation_hours,'min="1" max="168"')}
 ${field('IANA time zone','timezone','text',w.timezone)}<button class="btn primary" type="submit">Save changes</button></form>
 </div><div class="card"><h2>Workspace identity</h2><p><strong>${esc(w.name)}</strong></p><p class="small muted">Type: ${esc(w.kind)}<br>Verification: ${esc(w.status)}</p>
 ${notice(w.status==='demo'?'Verification pending: demo-only institutional workspace.':w.status==='pilot'?'Pilot is active for authorised use; external institutional verification and security controls remain pending.':'Workspace active.',(w.status==='demo'||w.status==='pilot')?'warn':'good')}</div></div>
 ${isSuperadmin()?'<div class="section-head"><h2>Resend email diagnostics</h2></div><div class="card"><p class="muted small">Test delivery to your own Super Admin email, separately from student QR and selfie attendance. No one-time code or API key is displayed.</p><button class="btn primary" data-click="test-resend-email">Send test email to my account</button></div>':''}
 ${teacherData?`<div class="section-head"><h2>Teachers & invitations</h2>${button('+ Invite teacher','new-teacher-invite','primary')}</div>
 <div class="card"><h3>Active teachers (${teachers.length})</h3>${teachers.map(t=>`<div class="list-row"><div><strong>${esc(t.name)}</strong><p class="muted small">${esc(t.email)}</p></div>${pill('active')}</div>`).join('')||empty('No teachers yet','Invite a teacher by email. They choose their own password using an expiring link.')}
 <h3 style="margin-top:18px">Recent invitations</h3>
 ${teacherData.invitations.map(i=>`<div class="list-row"><div><strong>${esc(i.name)}</strong><p class="muted tiny">${esc(i.email)} · Expires ${when(i.expires_at)}</p></div>${pill(i.accepted_at?'accepted':new Date(i.expires_at)<=new Date()?'expired':'pending')}</div>`).join('')||empty('No invitations sent yet')}</div>
 <div class="card"><h3>Assign teacher to an existing class</h3><p class="muted small">Teachers only see the classes assigned to them. You may also assign a teacher email when creating a new class.</p>
 ${teachers.length&&teacherData.classes.length?`<form data-form="assign-teacher"><div class="field"><label>Class</label><select name="class_id" required>${teacherData.classes.map(cl=>`<option value="${esc(cl.id)}">${esc(cl.title)}${cl.teacher_name?' · '+esc(cl.teacher_name):''}</option>`).join('')}</select></div>
 <div class="field"><label>Teacher</label><select name="teacher_id" required>${teachers.map(t=>`<option value="${esc(t.id)}">${esc(t.name)} (${esc(t.email)})</option>`).join('')}</select></div>
 <button class="btn primary" type="submit">Assign teacher to class</button></form>`:notice(teachers.length?'Create a class first to assign a teacher.':'Invite a teacher and have them activate their account before assigning a class.','warn')}</div>`:''}
<div class="section-head"><h2>Recent audit events</h2></div><div class="card">${audits.slice(0,30).map(a=>rowCard('◷',a.event,(a.actor||'System')+' · '+when(a.created_at))).join('')||empty('No audit events')}</div>`;
}
async function pageOffline(dest){
 const packs=await getAll('packs');
 const sessions=await api(`/api/workspaces/${state.wid}/sessions`).catch(()=>[]);
 dest.innerHTML=heading('Teacher tools','Offline manual attendance','Prepare an encrypted roster and take attendance without student accounts or selfies.')+
 `<div class="grid two"><div class="card"><h2>Prepare an offline class</h2><p class="muted small">Enter a passphrase to encrypt the roster on this teacher device. Student selfie check-in requires connectivity.</p>
 <form data-form="prepare"><div class="field"><label>Class session</label><select name="sid" required>${sessions.map(s=>`<option value="${esc(s.id)}">${esc(s.title)}</option>`).join('')}</select></div>${field('Device encryption passphrase','pass','password','','required minlength="10"')}<button class="btn primary">Prepare offline</button></form></div>
 <div class="card"><h2>Saved packs (${packs.length})</h2>${packs.map(x=>rowCard('▦','Offline roster',x.id,'',`unlock:${x.id}`)).join('')||empty('No prepared rosters')}</div></div>
 ${state.unlocked?renderUnlockedPack():''}`;
}
function renderUnlockedPack(){
 const {pack}=state.unlocked;
 return `<div class="section-head"><h2>Unlocked: ${esc(pack.session.title)}</h2><span class="pill amber">Locally prepared</span></div>
 <div class="card"><h3>Offline manual changes (${pack.ops.length})</h3><p class="muted small">Teacher changes are encrypted locally until you synchronise.</p>${button('Synchronise manual changes','sync-manual','primary')}</div>
 <div class="section-head"><h2>Offline roster</h2></div><div class="card">${pack.roster.map(l=>{
 const rec=[...pack.ops].reverse().find(x=>x.learner_id===l.id);
 return `<div class="list-row"><div><strong>${esc(l.name)}</strong><div class="muted tiny">${esc(l.student_code)} · ${rec?'Queued: '+rec.status:'No offline changes'}</div></div><div class="actions">${button('Present',`offline-manual:${l.id}:present`,'soft')}${button('Absent',`offline-manual:${l.id}:absent`,'outline')}</div></div>`
 }).join('')}</div>`;
}
async function prepareSession(sid,pass){if(pass.length<10)throw Error('Use an offline passphrase of at least 10 characters');
 const d=await api(`/api/sessions/${sid}`);
 const pack={session:d.session,roster:d.roster.map(l=>({id:l.id,name:l.name,student_code:l.student_code})),ops:[],savedAt:new Date().toISOString()};
 await saveDecryptedPack(pack,pass);state.unlocked={pack,pass};toast('Teacher roster encrypted and ready');await render();
}
async function unlockPack(id,pass){const row=await getItem('packs',id);if(!row)throw Error('Offline session pack not found');const pack=await decryptPack(row,pass);if(pack.session.workspace_id!==state.wid)throw Error('Wrong workspace');state.unlocked={pack,pass};toast('Offline pack unlocked');await render()}
async function saveManualOffline(learner_id,status){if(!state.unlocked)throw Error('Unlock a session first');const {pack,pass}=state.unlocked;if(!pack.roster.some(l=>l.id===learner_id))throw Error('Unknown learner');pack.ops=pack.ops.filter(o=>o.learner_id!==learner_id);pack.ops.push({learner_id,status,note:'Captured offline',device_at:new Date().toISOString()});await saveDecryptedPack(pack,pass);toast('Change encrypted and saved locally');await render()}
async function syncManual(){if(!state.unlocked)throw Error('Unlock a prepared session first');if(!navigator.onLine)throw Error('Connect to the internet before synchronising');
 const {pack,pass}=state.unlocked;let okay=0;const failed=[];
 for(const item of pack.ops){try{await api(`/api/sessions/${pack.session.id}/manual`,{method:'POST',body:item});okay++}catch(e){failed.push({item,error:e.message})}}
 pack.ops=failed.map(x=>x.item);await saveDecryptedPack(pack,pass);
 toast(`${okay} manual change(s) sent; ${failed.length} need attention`,!!failed.length);if(failed.length)toast(failed[0].error,true);await render();
}
async function openWorkspace(){
 openModal(`<h2>Create workspace</h2><p class="muted small">Individual educators can start immediately. Schools, universities and coaching institutions remain demo-only until independent verification (not available in this prototype).</p>
 <form data-form="new-workspace">${field('Workspace name','name','text','','required')}
 <div class="field"><label>Organisation type</label><select name="kind"><option value="educator">Independent educator</option><option value="school">School</option><option value="university">University / college</option><option value="coaching">Coaching institution</option></select></div>
 <button class="btn primary" type="submit">Create workspace</button></form>`);
}
function openTeacherInvitation(){
 if(!isSuperadmin())throw Error('Super Admin access required');
 openModal(`<h2>Invite teacher</h2><p class="muted small">The invitation will be emailed to this teacher. They can set their password and join only the selected workspace. The link expires after 48 hours.</p>
 <form data-form="invite-teacher">
 ${field('Teacher name','name','text','','required autocomplete="name"')}
 ${field('Teacher email','email','email','','required autocomplete="email"')}
 <button class="btn primary" type="submit">Send teacher invitation</button></form>`);
}
async function openCreateClass(){
 openModal(`<h2>Create class</h2><p class="muted small">Teachers must belong to this workspace. Leave the optional email blank to assign yourself.</p><form data-form="new-class">
 ${field('Class name','title','text','','required')}${field('Class code','code','text','','required')}${field('Teacher email (optional)','teacher_email','email')}
 <button class="btn primary" type="submit">Create class</button></form>`);
}
function openAllowedEmailImport(){
 if(!state.rosterClass)throw Error('Open a class roster first');
 openModal(`<h2>Import allowed emails</h2><p class="muted small">Paste one student ID and its assigned email per line. Only students already enrolled in this class will be updated. No emails are sent during import.</p>
 <form data-form="import-allowed-emails"><div class="field"><label for="allowed-email-csv">Student ID, Email</label><textarea id="allowed-email-csv" name="csv" rows="9" required maxlength="60000" spellcheck="false" placeholder="Student ID,Email&#10;STU001,student1@example.com&#10;STU002,student2@example.com"></textarea></div>
 <p class="muted small">Up to 300 students per import. All rows are validated before saving; pending codes for changed recipients are invalidated.</p><button class="btn primary" type="submit">Save allowed emails</button></form>`);
}
async function openCreateLearner(){
 const classes=await api(`/api/workspaces/${state.wid}/classes`);
 openModal(`<h2>Add student to roster</h2><p class="muted small">No student account is created. OTPs will only be sent to this assigned email.</p><form data-form="new-learner">
 ${field('Student name','name','text','','required')}${field('Student ID','student_code','text','','required')}${field('Assigned email','registered_email','email','','required autocomplete="off"')}
 <div class="field"><label>Class</label><select name="class_id">${classes.map(c=>`<option value="${esc(c.id)}" ${state.rosterClass===c.id?'selected':''}>${esc(c.title)}</option>`).join('')}</select></div>
 <button class="btn primary">Add student</button></form>`);
}
async function openCreateSession(prefill){
 const classes=await api(`/api/workspaces/${state.wid}/classes`);if(!classes.length)throw Error('Create or join a class first');
 openModal(`<h2>New attendance session</h2><p class="muted small">Create a rotating student check-in QR or prepare an encrypted teacher-only roster.</p><form data-form="new-session">
 <div class="field"><label>Class</label><select name="class_id" required>${classes.map(c=>`<option value="${esc(c.id)}" ${c.id===prefill?'selected':''}>${esc(c.title)}</option>`).join('')}</select></div>
 ${field('Session title','title','text','Attendance session','required')}${field('Duration in minutes','duration_min','number','60','required min="5" max="480"')}
 <button class="btn primary" type="submit">Create and open</button></form>`);
}
async function openCreateRole(){const data=state.rolesData;openModal(`<h2>Draft a custom role</h2><p class="muted small">A platform Super Admin may publish their own role; all actions are audited. Protected permissions remain restricted.</p>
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
  if(action==='switch-workspace'){const el=$('#workspace-select');if(!el)throw Error('Workspace selector missing');el.dispatchEvent(new Event('change',{bubbles:true}));return}
  if(action==='nav'){if(state.qrTimer){clearInterval(state.qrTimer);state.qrTimer=null}state.page=arg;state.selectedSession=null;await render();return}
  if(action==='test-resend-email'){const result=await api(`/api/workspaces/${encodeURIComponent(state.wid)}/admin/test-email`,{method:'POST',body:{}});toast(result.message);return}
  if(action==='refresh'){await render();return}
  if(action==='auth'){renderLogin(arg);return}
  if(action==='send-owner-email-code'){const email=$('[name=email]')?.value;const code=$('[name=code]')?.value;await api('/api/setup/email-code',{method:'POST',body:{email,code}});toast('Verification code requested. Check your email.');return}
  if(action==='demo'){$('[name=email]').value=arg;$('[name=password]').value='Demo123!';toast('Demo credentials filled. Select Sign in.');return}
  if(action==='logout'){
    if(state.qrTimer){clearInterval(state.qrTimer);state.qrTimer=null}if(navigator.onLine)await api('/api/auth/logout',{method:'POST'});
    state.me=null;state.unlocked=null;localStorage.removeItem('ae_snapshot');localStorage.removeItem('ae_workspace');renderLogin();return
  }
  if(action==='view-class'){state.classId=arg;state.selectedDay=state.selectedDay||dateISO(new Date());state.page='class-detail';await render();return}
  if(action==='view-class-day'){state.classId=arg;state.page='class-detail';await render();return}
  if(action==='new-timetable-slot'){openNewTimetableSlot();return}
  if(action==='timetable-attendance'){const slot=state.timetableSlots.find(s=>s.id===arg) || (await api(`/api/workspaces/${state.wid}/timetable`)).slots.find(s=>s.id===arg);if(!slot)throw Error('Refresh the timetable');state.classId=slot.class_id;openScheduleAttendance(slot);return}
  if(action==='remove-timetable-slot'){if(!window.confirm('Remove this lesson from the weekly timetable? Attendance records will not be deleted.'))return;await api(`/api/workspaces/${state.wid}/timetable/${encodeURIComponent(arg)}`,{method:'DELETE'});toast('Weekly lesson removed');await render();return}
  if(action==='delete-attendance-session'){
    if(!window.confirm('Delete this attendance session from the timetable? Only sessions with no student check-ins or attendance records can be deleted. This action is audited.'))return;
    await api(`/api/sessions/${encodeURIComponent(arg)}`,{method:'DELETE'});
    toast('Attendance session deleted from timetable');
    state.selectedSession=null;
    if(state.page==='simple-session')state.page='class-detail';
    await render();return;
  }
  if(action==='calendar-shift'){
    const d=dateFromISO(state.selectedDay||dateISO(new Date()));
    if(state.calendarView==='month')d.setMonth(d.getMonth()+Number(arg));
    else d.setDate(d.getDate()+(state.calendarView==='week'?7:1)*Number(arg));
    state.selectedDay=dateISO(d);await render();return;
  }
  if(action==='calendar-today'){state.selectedDay=state.timetableToday||dateISO(new Date());await render();return}
  if(action==='calendar-view'){state.calendarView=arg;await render();return}
  if(action==='select-date'){state.selectedDay=arg;await render();return}
  if(action==='schedule-attendance'){openScheduleAttendance();return}
  if(action==='simple-session'){state.selectedSession=arg;state.page='simple-session';await render();return}
  if(action==='back-class'){state.page='class-detail';await render();return}
  if(action==='projector'){window.open('/projector/'+encodeURIComponent(arg),'_blank','noopener');return}
   if(action==='import-allowed-emails'){openAllowedEmailImport();return}
   if(action==='edit-email'){
    const roster=await api(`/api/workspaces/${state.wid}/learners?class_id=${encodeURIComponent(state.rosterClass)}`);
    const l=roster.find(x=>x.id===arg);if(!l)throw Error('Student not found');
    openModal(`<h2>Update assigned email</h2><p class="muted small">${esc(l.name)} · ${esc(l.student_code)}</p><form data-form="edit-email"><input type="hidden" name="learner_id" value="${esc(l.id)}">${field('Student email','email','email',l.registered_email||'','required')}<button class="btn primary">Save email</button></form>`);return;
  }
  if(action==='simple-review'){
    const queue=await api(`/api/sessions/${state.selectedSession}/selfie-checkins`);
    const x=queue.items.find(s=>s.id===arg);if(!x)throw Error('Check-in not found');
    if(['confirmed','rejected'].includes(x.status))throw Error('This submission has already been reviewed');
    openModal(`<h2>Review selfie submission</h2><p class="muted small">${esc(x.name)} · ${esc(x.student_code)} · ${esc(x.status)}</p>
      ${reviewSelfieImage(x)}
      <p class="muted small">Review the image before making a decision. A selfie alone does not prove classroom presence.</p>
      <form data-form="review-selfie"><input type="hidden" name="checkin_id" value="${esc(x.id)}">
      <div class="field"><label>Decision</label><select name="decision"><option value="confirm">Confirm present</option><option value="flag">Flag for further review</option><option value="reject">Reject submission</option></select></div>
      <div class="field"><label>Reason</label><textarea name="reason" required minlength="4" maxlength="400" rows="3" placeholder="Document what you checked"></textarea></div><button class="btn primary">Save review</button></form>`);
    return;
  }
  if(action==='session'){await showSession(arg);return}
  if(action==='attendance-amend'){
    if(!hasAdmin())throw Error('Only a workspace administrator can correct finalised attendance');
    openModal(`<h2>Audited attendance correction</h2><p class="muted small">This finalised record can be corrected by an authorised administrator. A reason is required and will appear in the audit log.</p><form data-form="attendance-amend">
      <input type="hidden" name="session_id" value="${esc(arg)}"><input type="hidden" name="learner_id" value="${esc(arg2)}">
      <div class="field"><label>Status</label><select name="status"><option value="present">Present</option><option value="absent">Absent</option><option value="late">Late</option><option value="excused">Excused</option></select></div>
      <div class="field"><label>Correction reason</label><textarea name="reason" minlength="8" maxlength="400" rows="3" required></textarea></div><button class="btn primary">Save audited correction</button></form>`);
    return;
  }
  if(action==='selfie-photo'){
    const res=await fetch(`/api/selfie-checkins/${encodeURIComponent(arg)}/photo`,{credentials:'same-origin'});
    if(!res.ok)throw Error('Photo unavailable or expired');
    const url=URL.createObjectURL(await res.blob());
    const modal=openModal(`<h2>Private classroom selfie</h2><p class="muted small">Authorised teachers only. Do not download or share images. Selfie is not proof of physical presence.</p><img style="max-width:100%;max-height:60vh;border-radius:12px" src="${url}" alt="Student's submitted selfie">`);
    modal.addEventListener('click',evt=>{if(evt.target.closest('[data-click="close-modal"]')){URL.revokeObjectURL(url)}});
    return;
  }
  if(action==='selfie-review'){
    const item=await api(`/api/sessions/${state.selectedSession}/selfie-checkins`);
    const sub=item.items.find(x=>x.id===arg);if(!sub)throw Error('Check-in not found');
    if(['confirmed','rejected'].includes(sub.status))throw Error('This submission has already been reviewed');
    openModal(`<h2>Review selfie submission</h2><p class="muted small">${esc(sub.name)} · ${esc(sub.student_code)} · ${esc(sub.status)}</p>
      ${reviewSelfieImage(sub)}
      <p class="muted small">Confirm only after checking the student in person. Reject leaves attendance unresolved for manual correction.</p>
      <form data-form="review-selfie"><input type="hidden" name="checkin_id" value="${esc(sub.id)}">
      <div class="field"><label>Decision</label><select name="decision"><option value="confirm">Confirm present</option><option value="flag">Flag for further review</option><option value="reject">Reject submission</option></select></div>
      <div class="field"><label>Reason</label><textarea name="reason" minlength="4" maxlength="400" required rows="3" placeholder="Document what you checked"></textarea></div><button class="btn primary">Save review</button></form>`);
    return;
  }
  if(action==='finalize-selfies'){
    if(!confirm('Confirm all unflagged provisional submissions as Present? This does not prove physical presence; flagged entries remain unresolved.'))return;
    const result=await api(`/api/sessions/${arg}/selfie-finalize`,{method:'POST'});
    toast(`${result.confirmed} valid submission(s) finalised`);await showSession(arg);return;
  }

  if(action==='roster'){state.rosterClass=arg;state.page='learners';await render();return}
  if(action==='quick-session'){await openCreateSession(arg);return}
  if(action==='new-session'){await openCreateSession();return}
  if(action==='new-workspace'){await openWorkspace();return}
  if(action==='new-teacher-invite'){openTeacherInvitation();return}
  if(action==='new-class'){await openCreateClass();return}
  if(action==='new-learner'){await openCreateLearner();return}
  if(action==='new-role'){await openCreateRole();return}
  if(action==='role-detail'){await openRoleDetail(arg);return}
  if(action==='publish'){
    if(!confirm('Publish this role version? Publication can affect existing users.'))return;
    await api(`/api/role-drafts/${arg}/publish`,{method:'POST'});toast('Role published');await render();return
  }
  if(action==='stop-attendance'){
    if(!window.confirm('Stop attendance immediately? The QR will close and all unfinished student OTP/selfie check-ins will be blocked. Existing submissions and teacher manual marking will remain available.'))return;
    const result=await api(`/api/sessions/${encodeURIComponent(arg)}/stop`,{method:'POST'});
    if(state.qrTimer){clearInterval(state.qrTimer);state.qrTimer=null}
    toast(result.message);
    if(state.page==='simple-session')await render();
    else await showSession(arg);
    return;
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
  if(action==='prepare'){
    state.preferredSession=arg;state.page='offline';await render();toast('Choose the session and enter a passphrase to prepare offline');return
  }
  if(action==='unlock'){
    const pass=prompt('Enter your offline encryption passphrase:');if(pass!==null)await unlockPack(arg,pass);return
  }
  if(action==='offline-manual'){await saveManualOffline(arg,arg2);return}
  if(action==='sync-manual'){await syncManual();return}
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
  if(name==='login'){result=await api('/api/auth/login',{method:'POST',body:v});state.me=await api('/api/me');saveSnapshot();state.wid=localStorage.getItem('ae_workspace')||state.me.workspaces[0]?.id;if(!dataWorkspace())state.wid=state.me.workspaces[0]?.id;state.page='overview';toast('Signed in');await render();return}
  if(name==='register'){result=await api('/api/auth/register',{method:'POST',body:v});toast(result.message);renderLogin();return}
  if(name==='new-workspace'){result=await api('/api/workspaces',{method:'POST',body:v});state.me=await api('/api/me');saveSnapshot();state.wid=result.id;localStorage.setItem('ae_workspace',state.wid);state.page='overview';closeModal();toast(result.status==='demo'?'Demo-only institutional workspace created':'Educator workspace created');await render();return}
  if(name==='new-timetable-slot'){await api(`/api/workspaces/${state.wid}/timetable`,{method:'POST',body:v});closeModal();toast('Weekly lesson added');await render();return}
  if(name==='new-class'){await api(`/api/workspaces/${state.wid}/classes`,{method:'POST',body:v});closeModal();toast('Class created');state.page='classes';await render();return}
  if(name==='new-learner'){await api(`/api/workspaces/${state.wid}/learners`,{method:'POST',body:v});closeModal();toast('Student added');state.page='learners';await render();return}
  if(name==='schedule-attendance'){
     const start=new Date(`${v.date}T${v.start_time}:00`),end=new Date(`${v.date}T${v.end_time}:00`);
     if(!Number.isFinite(start.getTime())||!Number.isFinite(end.getTime())||end<=start)throw Error('Stop time must be after start time');
     const mins=(end-start)/60000;if(mins<5||mins>480)throw Error('Attendance window must be 5–480 minutes');
     result=await api(`/api/workspaces/${state.wid}/sessions`,{method:'POST',body:{class_id:v.class_id,title:v.title,starts_at:start.toISOString(),duration_min:mins}});
     closeModal();toast('Attendance scheduled');state.selectedSession=result.id;state.page='simple-session';await render();return;
  }
   if(name==='import-allowed-emails'){
      const result=await api(`/api/workspaces/${state.wid}/classes/${encodeURIComponent(state.rosterClass)}/allowed-emails`,{method:'POST',body:{csv:v.csv}});
      closeModal();toast(`${result.changed} emails saved · ${result.unchanged} already assigned`);await render();return;
   }
   if(name==='edit-email'){
     await api(`/api/workspaces/${state.wid}/learners/${v.learner_id}/registered-email`,{method:'POST',body:{email:v.email,class_id:state.rosterClass}});
     closeModal();toast('Assigned email updated');await render();return;
  }
  if(name==='new-session'){result=await api(`/api/workspaces/${state.wid}/sessions`,{method:'POST',body:v});closeModal();toast('Session created');await showSession(result.id);return}
  if(name==='new-role'){v.permissions=[...form.querySelectorAll('input[name=permission]:checked')].map(x=>x.value);await api(`/api/workspaces/${state.wid}/roles/drafts`,{method:'POST',body:v});closeModal();toast('Role draft submitted for publication');await render();return}
  if(name==='assign-role'){await api(`/api/workspaces/${state.wid}/roles/assign`,{method:'POST',body:v});closeModal();toast('Role assigned');await render();return}
  if(name==='invite-teacher'){
    result=await api(`/api/workspaces/${state.wid}/teacher-invitations`,{method:'POST',body:{name:v.name,email:v.email}});
    closeModal();toast(result.message);await render();return;
  }
  if(name==='assign-teacher'){
    result=await api(`/api/workspaces/${state.wid}/classes/${encodeURIComponent(v.class_id)}/assign-teacher`,{method:'POST',body:{teacher_id:v.teacher_id}});
    toast(result.message);await render();return;
  }
  if(name==='settings'){await api(`/api/workspaces/${state.wid}/settings`,{method:'POST',body:v});toast('Settings saved');await render();return}
   if(name==='attendance-amend'){await api(`/api/attendance/${v.session_id}/${v.learner_id}/amend`,{method:'POST',body:{status:v.status,reason:v.reason}});closeModal();toast('Audited correction saved');await showSession(v.session_id);return}
  if(name==='review-selfie'){await api(`/api/selfie-checkins/${v.checkin_id}/review`,{method:'POST',body:{decision:v.decision,reason:v.reason}});closeModal();toast('Selfie review recorded');if(state.page==='simple-session')await render();else await showSession(state.selectedSession);return}
  if(name==='review-appeal'){await api(`/api/appeals/${v.appeal_id}/review`,{method:'POST',body:{decision:v.decision,new_status:v.new_status,reason:v.reason}});closeModal();toast('Case reviewed');await render();return}
  if(name==='bulk-absent'){
     const ids=[...form.querySelectorAll('input[name=learner]:checked')].map(x=>x.value);
     if(!ids.length)throw Error('Select at least one learner');
     await api(`/api/sessions/${v.session_id}/reconcile`,{method:'POST',body:{items:ids.map(learner_id=>({learner_id,status:'absent'})),note:v.note}});
     closeModal();toast(`${ids.length} record(s) finalised`);await showSession(v.session_id);return
  }
  if(name==='prepare'){await prepareSession(v.sid,v.pass);return}
 }catch(e){error(e)}finally{if(button)button.disabled=false}
}
window.addEventListener('change',async evt=>{
  if(evt.target.id==='workspace-select'){
    const nextWid=evt.target.value;
    if(!state.me?.workspaces?.some(w=>w.id===nextWid)){
      evt.target.value=state.wid||'';
      toast('You do not have access to that workspace.',true);
      return;
    }
    if(nextWid===state.wid)return;
    if(state.qrTimer){clearInterval(state.qrTimer);state.qrTimer=null}
    if(state.scanTimer){clearInterval(state.scanTimer);state.scanTimer=null}
    if(state.scanStream?.getTracks){
      state.scanStream.getTracks().forEach(track=>track.stop());
      state.scanStream=null;
    }
    state.wid=nextWid;
    state.page='overview';
    state.classId=null;
    state.rosterClass=null;
    state.selectedSession=null;
    state.selectedDay=null;
    state.timetableSlots=[];
    state.teacherClasses=[];
    state.unlocked=null;
    localStorage.setItem('ae_workspace',state.wid);
    // Reload to prevent late responses from the previous workspace repainting this view.
    window.location.reload();
    return;
  }
  if(evt.target.id==='roster-class'){state.rosterClass=evt.target.value;await render()}
});
document.addEventListener('click',handleClick);
document.addEventListener('submit',handleSubmit);
boot().catch(error);
