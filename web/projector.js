'use strict';
(()=>{
 const id=location.pathname.split('/').pop(),$=x=>document.getElementById(x);
 let lastSlot=-1,closed=false;
 async function update(){
  try{
   const r=await fetch('/api/sessions/'+encodeURIComponent(id)+'/projector-status',{credentials:'same-origin',cache:'no-store'});
   if(!r.ok)throw Error('Projector access unavailable');const s=await r.json();
   $('title').textContent=s.title;$('count').textContent=s.checked_in;$('total').textContent=s.total;
   $('meter').style.width=(s.total?Math.min(100,100*s.checked_in/s.total):0)+'%';
   $('window').textContent='Attendance: '+new Date(s.starts_at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})+' to '+new Date(s.ends_at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
   $('flagged').textContent=s.flagged?`${s.flagged} submissions need teacher review`:'Individual submissions remain private';
   closed=s.closed||!s.enabled;
   $('status').textContent=closed?'Attendance is closed or email verification is unavailable.':'Counts update automatically · Student emails and selfies are never shown here.';
  }catch(e){closed=true;$('status').textContent=e.message}
 }
 function refreshQr(){const slot=Math.floor(Date.now()/30000);$('qr-time').textContent=closed?'Attendance closed':`Code refreshes in ${30-Math.floor(Date.now()/1000)%30}s`;if(slot!==lastSlot&&!closed){lastSlot=slot;$('qr').src='/api/sessions/'+encodeURIComponent(id)+'/student-qr.png?v='+slot}}
 setInterval(update,2500);setInterval(refreshQr,1000);update().then(refreshQr);
})();
