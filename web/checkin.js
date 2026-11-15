'use strict';
(() => {
 const $=id=>document.getElementById(id);
 let ticket=null,expiresAt=0,registeredEmail='',image=null,stream=null,completed=false;
 const token=new URL(location.href).searchParams.get('t');
 history.replaceState(null,'','/checkin');
 const status=(message,bad=false)=>{const el=$('result');el.hidden=false;el.classList.toggle('error',bad);el.textContent=message;};
 const closeCamera=()=>{if(stream){for(const t of stream.getTracks())t.stop();stream=null}const v=$('camera');v.srcObject=null;v.hidden=true;};
 window.addEventListener('pagehide',closeCamera);
 document.addEventListener('visibilitychange',()=>{if(document.hidden)closeCamera();});
 const step=n=>{for(let i=1;i<=3;i++){$('step'+i).classList.toggle('current',i===n)}$('email-form').hidden=n!==1;$('otp-form').hidden=n!==2;$('selfie-form').hidden=n!==3;$('result').hidden=true;};
 async function json(url,options={}){
  const response=await fetch(url,{cache:'no-store',credentials:'omit',...options});
  const data=await response.json().catch(()=>({detail:'Unexpected response'}));
  if(!response.ok)throw Error(data.detail||`Request failed (${response.status})`);
  return data;
 }
 const post=(path,body)=>json(path,{method:'POST',headers:{'Content-Type':'application/json','X-AttendEase-Request':'1'},body:JSON.stringify(body)});
 function tick(){if(!ticket||completed)return;const remaining=Math.max(0,Math.ceil((expiresAt-Date.now())/1000));$('countdown').textContent=remaining?`This check-in closes in ${remaining}s. The teacher's attendance stop time also applies.`:'Your link expired. Scan the current classroom QR again.';if(!remaining){['request-code','verify-code','submit'].forEach(id=>$(id).disabled=true);closeCamera();}}
 async function begin(){
  if(!token){status('Please scan the QR shown by your teacher.',true);return;}
  try{const data=await json('/api/public/checkin/start?t='+encodeURIComponent(token));
   if(data.preview_only){
    $('course').textContent=data.session_title||'Classroom QR preview';
    $('checkin-steps').hidden=true;
    $('countdown').textContent='Preview mode — no code will be emailed and no selfie can be uploaded.';
    status(data.message||'This QR is a preview. Ask your teacher for manual attendance.');
    return;
   }
   if(!data.otp_required)throw Error('Email verification is not enabled for this check-in.');
   ticket=data.ticket;expiresAt=Date.now()+data.expires_in_seconds*1000;
   $('course').textContent=data.session_title;step(1);setInterval(tick,1000);tick();
  }catch(e){status(e.message,true);$('course').textContent='Unable to open this classroom QR';}
 }
 $('email-form').addEventListener('submit',async event=>{
  event.preventDefault();registeredEmail=$('student-email').value.trim().toLowerCase();
  $('request-code').disabled=true;
  try{const data=await post('/api/public/checkin/request-code',{ticket,email:registeredEmail});step(2);status(data.message);}
  catch(e){status(e.message,true)}finally{$('request-code').disabled=false}
 });
 $('otp-form').addEventListener('submit',async event=>{
  event.preventDefault();$('verify-code').disabled=true;
  try{await post('/api/public/checkin/verify-code',{ticket,code:$('otp').value.trim()});step(3);}
  catch(e){status(e.message,true)}finally{$('verify-code').disabled=false}
 });
 $('open-camera').addEventListener('click',async()=>{
  try{if(!$('selfie-form') || $('selfie-form').hidden)throw Error('Verify your email first.');
   if(!navigator.mediaDevices?.getUserMedia)throw Error('Camera unavailable; ask your teacher for manual attendance.');
   stream=await navigator.mediaDevices.getUserMedia({audio:false,video:{facingMode:'user',width:{ideal:640},height:{ideal:640}}});
   const v=$('camera');v.srcObject=stream;v.hidden=false;await v.play();
   $('camera-placeholder').hidden=true;$('preview').hidden=true;$('capture').hidden=false;$('open-camera').hidden=true;
  }catch(e){closeCamera();status(e.message,true)}
 });
 $('capture').addEventListener('click',()=>{
  const v=$('camera');if(!stream||v.readyState<2){status('Camera is not ready yet.',true);return}
  const canvas=document.createElement('canvas');const factor=Math.min(1,640/Math.max(v.videoWidth,v.videoHeight));
  canvas.width=Math.round(v.videoWidth*factor);canvas.height=Math.round(v.videoHeight*factor);
  const ctx=canvas.getContext('2d');ctx.translate(canvas.width,0);ctx.scale(-1,1);ctx.drawImage(v,0,0,canvas.width,canvas.height);
  image=canvas.toDataURL('image/jpeg',0.72);
  $('preview').src=image;$('preview').hidden=false;$('camera-placeholder').hidden=true;
  $('capture').hidden=true;$('retake').hidden=false;closeCamera();
 });
 $('retake').addEventListener('click',()=>{image=null;$('preview').hidden=true;$('preview').removeAttribute('src');$('retake').hidden=true;$('open-camera').hidden=false;$('camera-placeholder').hidden=false;});
 $('selfie-form').addEventListener('submit',async event=>{
  event.preventDefault();if(completed)return;
  if(!image){status('Take your selfie first or ask the teacher for a manual alternative.',true);return}
  if(!$('consent').checked){status('Read and accept the photo notice or ask for manual attendance.',true);return}
  $('submit').disabled=true;
  try{const r=await post('/api/public/checkin',{ticket,image,consent:true});
   completed=true;closeCamera();image=null;$('selfie-form').hidden=true;
   $('course').textContent='Attendance submitted';status(r.status==='flagged'?'Your submission needs teacher review.':'Your check-in was received. Your teacher will confirm attendance.');$('countdown').textContent='You may close this page.';
  }catch(e){status(e.message,true);$('submit').disabled=false}
 });
 begin();
})();
