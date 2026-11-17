'use strict';
const $=id=>document.getElementById(id);
const token=new URLSearchParams(location.hash.replace(/^#/, '')).get('token')||'';
function message(text,failed=false){$('join-message').textContent=text;$('join-message').className=failed?'notice warn':'notice';}
async function call(path,body){
  const res=await fetch(path,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-AttendEase-Request':'1'},body:JSON.stringify(body),cache:'no-store'});
  const data=await res.json().catch(()=>({detail:'Unexpected response from the server'}));
  if(!res.ok)throw Error(data.detail||'Request failed');
  return data;
}
async function start(){
  if(!token){message('No invitation token was provided. Open the link you received by email.',true);return;}
  try{
    const info=await call('/api/public/teacher-invitations/preview',{token});
    $('join-workspace').textContent='Workspace: '+info.workspace;
    $('join-email').textContent='Teacher: '+info.name+' ('+info.email+')';
    $('join-details').classList.remove('hidden');
    if(info.existing_account){
      $('join-password-row').classList.add('hidden');
      $('join-password').required=false;
      $('existing-note').classList.remove('hidden');
      $('join-submit').textContent='Join with my signed-in account';
      message('Already have an account? Sign in first using your invited email.');
    }else message('Set your password to activate your teacher account.');
  }catch(e){message(e.message,true);}
}
$('join-form').addEventListener('submit',async e=>{
  e.preventDefault();
  const b=$('join-submit');b.disabled=true;
  try{
    const result=await call('/api/public/teacher-invitations/accept',{token,password:$('join-password').value});
    message(result.message);
    $('join-form').classList.add('hidden');
    $('existing-note').classList.add('hidden');
    $('join-password').value='';
  }catch(e){message(e.message,true);}
  finally{b.disabled=false;}
});
start();