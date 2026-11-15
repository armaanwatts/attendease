'use strict';
(()=>{
 const id=location.pathname.split('/').pop(),$=x=>document.getElementById(x);
 let lastSlot=-1,closed=true,preview=true;
 async function update(){
  try{
   const r=await fetch('/api/sessions/'+encodeURIComponent(id)+'/projector-status',{credentials:'same-origin',cache:'no-store'});
   if(!r.ok)throw Error('Projector access unavailable');const s=await r.json();
   $('title').textContent=s.title;$('count').textContent=s.checked_in;$('total').textContent=s.total;
   $('meter').style.width=(s.total?Math.min(100,100*s.checked_in/s.total):0)+'%';
   $('window').textContent='Attendance: '+new Date(s.starts_at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})+' to '+new Date(s.ends_at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
   $('flagged').textContent=s.flagged?`${s.flagged} submissions need teacher review`:'Individual submissions remain private';
   closed=!s.qr_available;preview=!s.enabled;
   $('mode').textContent=closed?'ATTENDANCE NOT OPEN':preview?'QR PREVIEW — STUDENT CHECK-IN DISABLED':'SCAN TO MARK ATTENDANCE';
   $('clock').textContent=preview?'QR preview':'Live attendance';
   $('qr').hidden=closed;
   $('status').textContent=closed?'The QR is available only during the scheduled attendance window.':preview?'PREVIEW ONLY: Scanning this QR will not record attendance. Student email verification and selfie collection are disabled.':'Live classroom check-in · Counts update automatically · Student emails and selfies are private.';
  }catch(e){closed=true;$('qr').hidden=true;$('status').textContent=e.message}
 }
 function refreshQr(){const slot=Math.floor(Date.now()/30000);$('qr-time').textContent=closed?'QR unavailable outside the session time':`${preview?'Preview QR':'Live QR'} refreshes in ${30-Math.floor(Date.now()/1000)%30}s`;if(slot!==lastSlot&&!closed){lastSlot=slot;$('qr').src='/api/sessions/'+encodeURIComponent(id)+'/student-qr.png?v='+slot}}
 $('qr').addEventListener('error',()=>{$('status').textContent='Could not load the QR. Refresh the projector page or contact your administrator.'});
 setInterval(update,2500);setInterval(refreshQr,1000);update().then(refreshQr);
})();
