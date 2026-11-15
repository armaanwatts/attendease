'use strict';
(() => {
 const $=id=>document.getElementById(id);
 let ticket=null,expiresAt=0,stream=null,image=null,submitted=false;
 const token=new URL(location.href).searchParams.get('t');
 // Do not leave the QR code in history, or transmit it to another origin.
 history.replaceState(null,'','/checkin');
 const status=(msg,isError=false)=>{const box=$('result');box.hidden=false;box.classList.toggle('error',isError);box.textContent=msg};
 const closeCamera=()=>{if(stream){stream.getTracks().forEach(t=>t.stop());stream=null}const v=$('camera');v.srcObject=null;v.hidden=true};
 window.addEventListener('pagehide',closeCamera);
 document.addEventListener('visibilitychange',()=>{if(document.hidden)closeCamera()});
 async function json(url,options={}){
   const res=await fetch(url,{cache:'no-store',credentials:'omit',...options});
   const body=await res.json().catch(()=>({detail:'Unexpected response'}));
   if(!res.ok)throw Error(body.detail||`Unable to complete request (${res.status})`);
   return body;
 }
 function displayTimer(){if(!ticket||submitted)return;const remaining=Math.max(0,Math.ceil((expiresAt-Date.now())/1000));$('countdown').textContent=remaining?`Finish before this check-in link expires: ${remaining}s`:'This check-in link expired. Scan the updated classroom QR again.';if(remaining===0){$('submit').disabled=true;closeCamera()}}
 async function begin(){
  if(!token){status('Please scan the classroom QR displayed by your teacher.',true);$('course').textContent='No active QR supplied.';return}
  try{
   const info=await json('/api/public/checkin/start?t='+encodeURIComponent(token));
   ticket=info.ticket;expiresAt=Date.now()+info.expires_in_seconds*1000;
   $('course').textContent=info.session_title;
   $('checkin-form').hidden=false;$('countdown').textContent=info.notice;
   setInterval(displayTimer,1000);
  }catch(e){$('course').textContent='Unable to open this classroom QR.';status(e.message,true)}
 }
 $('open-camera').addEventListener('click',async()=>{
  try{
   if(!navigator.mediaDevices?.getUserMedia)throw Error('This browser cannot access a live camera. Ask your teacher for a manual check-in.');
   stream=await navigator.mediaDevices.getUserMedia({audio:false,video:{facingMode:'user',width:{ideal:640},height:{ideal:640}}});
   const v=$('camera');v.srcObject=stream;v.hidden=false;$('camera-placeholder').hidden=true;$('preview').hidden=true;
   await v.play();$('capture').hidden=false;$('open-camera').hidden=true;$('retake').hidden=true;
  }catch(e){closeCamera();status('Camera access failed. Check browser permissions or ask your teacher for a manual alternative. '+e.message,true)}
 });
 $('capture').addEventListener('click',()=>{
  const v=$('camera');if(!stream||v.readyState<2){status('Camera not ready. Try again.',true);return}
  const canvas=document.createElement('canvas');const max=640;
  const factor=Math.min(1,max/Math.max(v.videoWidth,v.videoHeight));
  canvas.width=Math.max(1,Math.round(v.videoWidth*factor));canvas.height=Math.max(1,Math.round(v.videoHeight*factor));
  const ctx=canvas.getContext('2d');ctx.translate(canvas.width,0);ctx.scale(-1,1);ctx.drawImage(v,0,0,canvas.width,canvas.height);
  image=canvas.toDataURL('image/jpeg',0.72);
  $('preview').src=image;$('preview').hidden=false;$('camera-placeholder').hidden=true;
  $('capture').hidden=true;$('retake').hidden=false;$('open-camera').hidden=true;closeCamera();
  $('result').hidden=true;
 });
 $('retake').addEventListener('click',()=>{image=null;$('preview').hidden=true;$('preview').removeAttribute('src');$('camera-placeholder').hidden=false;$('retake').hidden=true;$('open-camera').hidden=false;$('result').hidden=true});
 $('checkin-form').addEventListener('submit',async evt=>{
  evt.preventDefault();if(submitted)return;
  if(!image){status('Please take a live selfie before submitting. If you cannot, ask your teacher for manual attendance.',true);return}
  if(!$('consent').checked){status('Please read the photo notice and confirm your choice.',true);return}
  if(!ticket || Date.now()>expiresAt){status('Your check-in link has expired. Scan the current classroom QR.',true);return}
  const button=$('submit');button.disabled=true;button.textContent='Submitting…';
  try{
   const result=await json('/api/public/checkin',{method:'POST',headers:{'Content-Type':'application/json','X-AttendEase-Request':'1'},body:JSON.stringify({ticket,student_id:$('student-id').value.trim(),image,consent:true})});
   submitted=true;image=null;$('checkin-form').hidden=true;$('course').textContent='You can close this page.';
   status(result.status==='flagged'?'Submitted for teacher review. You are not automatically marked present.':'Selfie received provisionally. Your teacher will finalise attendance.');
  }catch(e){status(e.message,true);button.disabled=false;button.textContent='Submit check-in'}
 });
 begin();
})();
