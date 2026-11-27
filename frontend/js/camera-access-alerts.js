(()=>{'use strict';if(window.CameraAccessAlerts)return;
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let current=null, busy=false, stopped=false;
let liveSince=null, generation=0, pollingGeneration=null, openRequest=0;
let manualOpening=false;
const shown=new Map();
const dialog=()=>document.getElementById('ca-live-alert');
async function api(path,body){const r=await fetch('/api/camera-access'+path,{credentials:'include',cache:'no-store',...(body?{method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'XMLHttpRequest'},body:JSON.stringify(body)}:{})});if(r.status===401||r.status===403)stopped=true;if(!r.ok){let msg='Access alert request failed ('+r.status+')';try{const x=await r.json();if(typeof x.detail==='string')msg=x.detail;}catch(_){}throw Error(msg);}return r.json();}
function dom(){if(document.querySelector('#ca-live-alert'))return;const style=document.createElement('style');style.textContent=`#ca-live-alert{margin:auto;background:#10202e;color:#e9f2f9;border:1px solid #54748c;border-top:4px solid #f6b65b;border-radius:12px;width:min(680px,94vw);max-height:90vh;padding:24px;font-family:system-ui;box-shadow:0 20px 80px #0009}#ca-live-alert::backdrop{background:#01070dc4}#ca-live-alert header,#ca-live-alert footer{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}#ca-live-alert h2{margin:0 0 15px;font-size:22px}#ca-live-alert img{max-width:100%;height:190px;object-fit:contain;background:#070e16;border-radius:8px}#ca-live-alert .ca-images{display:flex;gap:15px;justify-content:center;margin:18px 0}#ca-live-alert button,#ca-live-alert a{background:#19354a;border:1px solid #4c6c84;color:#e6f4ff;border-radius:6px;padding:10px;cursor:pointer;text-decoration:none;font-size:13px}#ca-live-alert textarea{box-sizing:border-box;width:100%;background:#091520;color:#fff;border:1px solid #425e73;padding:10px;margin:12px 0;min-height:60px}#ca-live-alert p{color:#bdcedb;line-height:1.5}#ca-live-alert .ca-img-missing{padding:24px;background:#0a1620;border-radius:8px}#ca-live-error{color:#ffd393!important}`;document.head.appendChild(style);
const d=document.createElement('dialog');d.id='ca-live-alert';d.setAttribute('aria-labelledby','ca-live-title');d.innerHTML=`<header><h2 id="ca-live-title">Camera access alert</h2><button data-close>Close</button></header><div id="ca-live-body"></div><label>Review note<textarea id="ca-live-note" maxlength="2000" placeholder="Required for false recognition or resolution"></textarea></label><p id="ca-live-error" role="status"></p><footer><button data-action="acknowledge">Acknowledge</button><button data-action="false_recognition">False recognition</button><button data-action="resolve">Resolve with note</button></footer>`;document.body.appendChild(d);d.querySelector('[data-close]').onclick=()=>d.close();d.querySelectorAll('[data-action]').forEach(b=>b.onclick=()=>decide(b.dataset.action));}
function render(a,keepNote=false){dom();const d=document.querySelector('#ca-live-alert');const note=keepNote?document.querySelector('#ca-live-note').value:'';current=a;shown.set(a.id,performance.now());
const titles={not_whitelisted:'Person not authorized for this camera',unknown:'Unidentified person in restricted area',unverifiable:'Unable to verify access',allowed:'Authorized person recognized'};
d.querySelector('#ca-live-title').textContent=a.status==='resolved'?'Access alert resolved':a.status==='dismissed'?'Marked as false recognition':titles[a.reason]||'Camera access alert';
d.querySelector('#ca-live-body').innerHTML=`<p><strong>${esc(a.identity_name||'Identity not verified')}</strong><br>${esc(a.camera)} · ${esc(new Date(a.first_seen_at).toLocaleString())}</p><div class="ca-images">${a.snapshot_url?`<img src="${esc(a.snapshot_url)}" alt="Captured evidence">`:'<span class="ca-img-missing">No saved image</span>'}${a.reference_url?`<img src="${esc(a.reference_url)}" alt="Known person reference">`:''}</div><p>Status: ${esc(a.status)}${a.similarity!=null?' · Face similarity: '+(a.similarity*100).toFixed(1)+'% (not a probability)':''}</p>${a.resolution_note?`<p>${esc(a.resolution_note)}</p>`:''}<p>${a.identity_id?`<a href="/admin/unknown?view=${encodeURIComponent(a.identity_id)}&from=/admin/camera-access">Review person and sightings</a> `:''}<a href="/admin/camera-access${a.identity_id?'?person='+encodeURIComponent(a.identity_id):''}">Camera access rules</a></p><p>Acknowledging does not grant access. False recognition records this alert review; correct identity associations separately.</p><details><summary>Audit history</summary>${(a.history||[]).map(h=>`<p>${esc(new Date(h.at).toLocaleString())} · ${esc(h.action.replace('camera_access_','').replaceAll('_',' '))}${h.by?' · '+esc(h.by):''}</p>`).join('')||'<p>No additional history.</p>'}</details>`;
d.querySelectorAll('img').forEach(img=>img.onerror=()=>{const m=document.createElement('span');m.className='ca-img-missing';m.textContent='Image expired or unavailable; alert history retained';img.replaceWith(m);});
d.querySelectorAll('[data-action]').forEach(b=>b.disabled=!['new','acknowledged'].includes(a.status)||b.dataset.action==='acknowledge'&&a.status==='acknowledged');document.querySelector('#ca-live-note').value=note;document.querySelector('#ca-live-error').textContent='';if(!d.open)d.showModal();}
async function open(id){
  const request=++openRequest;
  manualOpening=true;
  try {
    const alert=await api('/alerts/'+encodeURIComponent(id));
    if (request===openRequest) render(alert);
  } catch(error) {
    const feedback=document.getElementById('ca-live-error');
    if (feedback) feedback.textContent=error.message;
  } finally {
    if (request===openRequest) manualOpening=false;
  }
}
async function decide(action){if(busy||!current)return;busy=true;const note=document.querySelector('#ca-live-note').value;try{await api('/alerts/'+current.id+'/decision',{version:current.version,action,note});document.querySelector('#ca-live-alert').close();window.dispatchEvent(new CustomEvent('camera-access-updated'));}catch(e){document.querySelector('#ca-live-error').textContent=e.message;if(e.message.includes('changed')){const fresh=await api('/alerts/'+current.id);render(fresh,true);document.querySelector('#ca-live-error').textContent='Alert changed. Your note was preserved; review the updated evidence before deciding.';}}finally{busy=false;}}

async function poll(){
  const view=generation;
  if (stopped || document.hidden || pollingGeneration===view) return;
  pollingGeneration=view;
  const active=()=>generation===view && !document.hidden;
  try {
    if (liveSince===null) {
      const baseline=await api('/live-alerts');
      if (!active() || !baseline.since) return;
      liveSince=baseline.since;
    }
    if (dialog()?.open) {
      if (busy || manualOpening) return;
      const id=current.id;
      const updated=await api('/alerts/'+encodeURIComponent(id));
      if (active() && dialog()?.open && current?.id===id && !busy &&
          !manualOpening && updated.version!==current.version) render(updated,true);
      return;
    }
    if (manualOpening) return;
    const request=openRequest;
    const canOpen=()=>active() && request===openRequest && !manualOpening && !dialog()?.open;
    const started=performance.now();
    const live=await api('/live-alerts?since='+encodeURIComponent(liveSince));
    if (!canOpen()) return;
    // Entries outlive the server's 30-second display window, then leave memory.
    for (const [id,time] of shown) if (started-time>60000) shown.delete(id);
    const id=live.ids.find(candidate=>!shown.has(candidate));
    if (!id) return;
    const alert=await api('/alerts/'+encodeURIComponent(id));
    if (canOpen() && alert.status==='new' && !shown.has(id) && performance.now()-started<30000) {
      render(alert);
    }
  } catch (_) {
    // A later poll can recover a recent alert after a transient network error.
  } finally {
    if (pollingGeneration===view) pollingGeneration=null;
  }
}
function resetLiveWindow(){
  generation++;
  liveSince=null;
  if (!document.hidden) poll();
}
window.CameraAccessAlerts={open};
window.addEventListener('camera-access-updated',poll);
document.addEventListener('visibilitychange',resetLiveWindow);
window.addEventListener('pageshow',event=>{if(event.persisted) resetLiveWindow();});
window.addEventListener('pagehide',()=>{generation++;liveSince=null;});
window.addEventListener('online',resetLiveWindow);
setInterval(poll,5000);
poll();
})();
