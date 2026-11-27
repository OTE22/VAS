/* Vehicle review keeps the modal open across decisions and navigation. */
'use strict';
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state = {page:1, knownPage:1, rows:[], total:0, knownTotal:0, reviewIndex:0, review:null, known:null, references:[], imageMode:false, imageUrl:null, request:0, knownRequest:0, reviewRequest:0, knownModalRequest:0, knownBusy:false, busy:false, pipelines:[], pipelineData:null};
let ownerSelection=[], ownerSearchRevision=0, ownerEnrollment=null, ownerLoading=false;
const ownerSummary = people => (people || []).length ? `<p class="owner-summary">Recorded owner: ${people.map(p=>escapeHTML(p.name)).join(', ')}</p>` : '';
function ownerPhoto(person) {
  const url=person.photo_url;
  return typeof url==='string' && /^\/(?!\/)/.test(url) && !url.includes('..') && !url.includes('\\')
    ? `<img src="${escapeHTML(url)}" alt="" loading="lazy">` : '<span class="owner-avatar"><i class="fas fa-user" aria-hidden="true"></i></span>';
}
function ownerLabel(person) {
  return `${ownerPhoto(person)}<span class="owner-copy"><strong>${escapeHTML(person.name)}</strong><small>${escapeHTML(person.person_code || 'Known person')}${person.status && !['active','promoted'].includes(person.status)?' · '+escapeHTML(person.status):''}</small></span>`;
}
function renderOwners() {
  $('#owner-selected').innerHTML=ownerSelection.map(p=>`<div class="owner-person">${ownerLabel(p)}<button type="button" class="owner-remove" data-remove-owner="${escapeHTML(p.id)}" aria-label="Remove ${escapeHTML(p.name)} as owner">Remove</button></div>`).join('');
  $$('[data-remove-owner]').forEach(b=>b.addEventListener('click',()=>{
    if(state.knownBusy || ownerLoading)return;
    ownerSelection=ownerSelection.filter(p=>p.id!==b.dataset.removeOwner);renderOwners();
    $('#owner-status').textContent='Owner change will be applied when you save the vehicle.';
  }));
}
function resetOwners(people=[]) {
  ownerSearchRevision++;ownerSelection=[...people];$('#owner-search').value='';$('#owner-results').replaceChildren();
  $('#owner-status').textContent=people.length?'Recorded owners are shown above.':'Leave blank if the owner is unknown.';renderOwners();
}
function chooseOwner(person) {
  if(!ownerSelection.some(p=>p.id===person.id)) {
    if(ownerSelection.length>=20)throw Error('A vehicle can have up to 20 recorded owners.');
    ownerSelection.push(person);
  }
  ownerSearchRevision++;$('#owner-results').replaceChildren();$('#owner-search').value='';renderOwners();
  $('#owner-status').textContent='Owner selected. Save the vehicle to keep this link.';
}
async function searchOwners() {
  const q=$('#owner-search').value.trim(), revision=++ownerSearchRevision, draft=state.knownModalRequest;
  $('#owner-results').replaceChildren();
  if(q.length<2) {$('#owner-status').textContent='Enter at least two characters to search.';return;}
  $('#owner-status').textContent='Searching known people…';
  try {
    const data=await api('/people?q='+encodeURIComponent(q));
    if(revision!==ownerSearchRevision || draft!==state.knownModalRequest || state.knownBusy)return;
    const people=data.items.filter(p=>!ownerSelection.some(o=>o.id===p.id));
    $('#owner-status').textContent=people.length?'Select a person below.':'No additional matching people. You can use Add new person.';
    $('#owner-results').innerHTML=people.map(p=>`<button type="button" class="owner-person" data-select-owner="${escapeHTML(p.id)}">${ownerLabel(p)}<span>Select</span></button>`).join('');
    $$('[data-select-owner]').forEach(b=>b.addEventListener('click',()=>{if(!state.knownBusy && !ownerLoading)try{chooseOwner(people.find(p=>p.id===b.dataset.selectOwner));}catch(e){message(e.message,true,'#known-message');}}));
  } catch(e) {if(revision===ownerSearchRevision && draft===state.knownModalRequest)$('#owner-status').textContent='Search failed. Please try again.';}
}
async function addOwnerPerson() {
  if(state.knownBusy || ownerLoading || ownerEnrollment)return;
  if(typeof window.openUploadModal!=='function' || !window.ModalStack || !$('#uploadModal')) {
    message('Add Person is still loading. Try again in a moment.',true,'#known-message');return;
  }
  const context={draft:state.knownModalRequest};ownerEnrollment=context;
  // A native dialog occupies the browser top layer. Suspend it while the shared
  // Add Person modal is open, retaining all fields and the selected photo file.
  const returnToVehicle=()=>{
    if(ownerEnrollment!==context || state.knownModalRequest!==context.draft)return;
    ownerEnrollment=null;
    if(!context.suspended && !$('#known-dialog').open)return;
    showDialog('known-dialog');$('#owner-add-person').focus();
  };
  try {
    const opened=await window.openUploadModal(null,{
      onOpen:()=>{
        if(ownerEnrollment!==context || state.knownModalRequest!==context.draft || !$('#known-dialog').open)return false;
        context.suspended=true;$('#known-dialog').close();return true;
      },
      onSaved: data=>{
        if(ownerEnrollment!==context || state.knownModalRequest!==context.draft || !data.identity_id)return;
        ownerLoading=true;$('#owner-status').textContent='Loading saved person…';
        api('/people/'+encodeURIComponent(data.identity_id)).then(person=>{
          if(state.knownModalRequest!==context.draft)return;
          chooseOwner(person);
        }).catch(()=>{if(state.knownModalRequest===context.draft)message('The person was saved. Search their name to select them as owner.',true,'#known-message');})
          .finally(()=>{if(state.knownModalRequest===context.draft)ownerLoading=false;});
      },
      onClose:returnToVehicle
    });
    if(!opened)returnToVehicle();
  } catch(e) {returnToVehicle();message('Could not open Add Person. Please try again.',true,'#known-message');}
}

const timeLabel = value => value ? new Date(value).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'medium'}) : '—';
function ocrReadingCard(candidate, index) {
  const single = candidate.ocr_mode === 'single_raw';
  const previousDual = candidate.ocr_mode === 'dual_raw';
  const raw = typeof candidate.ocr_raw_text === 'string' ? candidate.ocr_raw_text :
    (candidate.lines || []).map(line => line.text || '').join('\n');
  const reading = raw.trim() ? `<p class="ocr-reading" dir="auto" style="white-space:pre-wrap">${escapeHTML(raw)}</p>` : '<p>No text returned.</p>';
  if (previousDual) {
    return `<div class="previous-ocr"><strong>Previous OCR results · crop ${index+1}</strong><p class="muted">This sighting was saved by the previous two-reader setup. New captures use one PaddleOCR reader.</p><details><summary>View saved readings</summary>${reading}</details></div>`;
  }
  const heading = single ? 'Plate reading' : 'Saved plate reading';
  const label = single ? `PaddleOCR${candidate.ocr_device === 'gpu:0' ? ' · GPU' : ''} · single reader` : 'Historical OCR record';
  const suggestions = (candidate.parsing?.suggestions || []).map(s => `<button type="button" data-ocr-suggestion="${escapeHTML(s.plate)}">Use suggestion ${escapeHTML(s.plate)}</button>`).join('');
  return `<div><strong>${heading} · crop ${index+1}</strong><p class="muted ocr-engine">${label}</p>${reading}${suggestions}<p class="muted">Compare the reading with the image before confirming.</p></div>`;
}

function captureFields(value) {
  const date = value ? new Date(value) : null;
  const valid = date && !Number.isNaN(date.getTime());
  const day = valid ? date.toLocaleDateString(undefined,{year:'numeric',month:'short',day:'2-digit'}) : '—';
  const clock = valid ? date.toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}) : '—';
  return `<div class="capture-fields"><span><span class="capture-field-label">Date</span><span class="capture-date">${escapeHTML(day)}</span></span><span><span class="capture-field-label">Time</span><span class="capture-time">${escapeHTML(clock)}</span></span></div>`;
}

const stateLabel = value => ({pending:'Needs review',confirmed:'Operator confirmed',rejected:'Association rejected',unreadable:'Plate unreadable',processing:'Processing',failed:'Processing needs retry'})[value] || value;

async function api(path, options={}) {
  const headers = {'X-Requested-With':'XMLHttpRequest', ...(options.headers || {})};
  if (options.body && !(options.body instanceof FormData)) headers['Content-Type'] = 'application/json';
  const response = await fetch('/api/vehicles' + path, {...options, headers, credentials:'include'});
  if (!response.ok) {
    let text = 'Request failed (' + response.status + ').';
    try { const data = await response.json(); text = typeof data.detail === 'string' ? data.detail : text; } catch (_) { /* keep status */ }
    throw new Error(text);
  }
  return response.json();
}
function message(text, error=false, target='#vehicle-message') {
  const element = $(target); element.textContent = text; element.classList.toggle('error',error); element.hidden = !text;
}
function filters() {
  const query = new URLSearchParams();
  for (const [key,value] of new FormData($('#vehicle-filters'))) {
    if (!value) continue;
    query.set(key, ['start','end'].includes(key) ? new Date(value).toISOString() : value);
  }
  return query;
}
function cameraName(id) {return state.pipelines.find(p=>p.pipeline_id===id)?.name || id;}
function empty(title, text) {return `<div class="empty-state"><i class="fas fa-search" aria-hidden="true"></i><h3>${escapeHTML(title)}</h3><p>${escapeHTML(text)}</p></div>`;}
function crossingLabel(row) {
  const direction = {entering:'Entering', leaving:'Leaving'}[row.crossing_direction];
  return direction ? `${direction}${row.crossing_motion==='up'?' ↑':row.crossing_motion==='down'?' ↓':''}` : 'Direction not recorded';
}
function sightingCard(row) {
  const status=['confirmed','unreadable','rejected'].includes(row.review_state)?row.review_state:'';
  const match=row.visual_similarity !== undefined ? 'Visual similarity '+Math.round(row.visual_similarity*100)+'%' : (row.processing_state==='done'?'Evidence retained':stateLabel(row.processing_state));
  const direction=crossingLabel(row);
  const plate=row.plate || (row.review_state==='pending' && row.processing_state==='done'?'Awaiting plate review':row.processing_state==='done'?'Plate unreadable':'Plate unavailable');
  return `<button type="button" class="vehicle-card" data-sighting="${escapeHTML(row.id)}"><div class="card-media">${row.images_expired_at?'<span class="capture-expired">Images expired<br><small>Plate history retained</small></span>':`<img loading="lazy" src="${escapeHTML(row.image_url)}" alt="Vehicle captured ${escapeHTML(timeLabel(row.captured_at))}">`}<div class="card-statusbar"><span class="card-state ${status}">${escapeHTML(stateLabel(row.review_state))}</span><span class="media-type">${escapeHTML(row.vehicle_type==='license_plate'?'plate':row.vehicle_type)}</span></div></div><div class="card-body"><div class="plate-row"><span dir="auto" class="plate-label ${row.plate?(row.review_state==='confirmed'?'':'unconfirmed'):'missing'}">${escapeHTML(plate)}</span><span class="plate-country">${escapeHTML(row.country)}</span></div><h3>${escapeHTML(row.known_vehicle_name || cameraName(row.pipeline_id))}</h3>${captureFields(row.captured_at)}${row.known_vehicle_name?`<p><i class="fas fa-video" aria-hidden="true"></i>${escapeHTML(cameraName(row.pipeline_id))}</p>`:''}${ownerSummary(row.known_vehicle_owners)}${direction?`<p class="crossing-direction" data-direction="${escapeHTML(row.crossing_direction || 'not-recorded')}">${escapeHTML(direction)}</p>`:''}<div class="card-footer"><span>${escapeHTML(match)}</span><span>Review sighting <i class="fas fa-arrow-right" aria-hidden="true"></i></span></div></div></button>`;
}
function renderActiveFilters() {
  const labels={plate:'Plate',pipeline_id:'Camera',start:'From',end:'To',review:'Review',vehicle_type:'Type',processing:'Processing',readability:'Plate readability'};
  const fields=Array.from($('#vehicle-filters').elements).filter(el=>labels[el.name] && el.value);
  $('#advanced-filter-count').textContent=fields.filter(el=>!['plate','pipeline_id','readability'].includes(el.name)).length || '';
  $('#active-filters').hidden=!fields.length || state.imageMode;
  $('#active-filters').innerHTML=fields.map(el=>{
    const value=el.tagName==='SELECT'?el.selectedOptions[0].textContent:el.value.replace('T',' ');
    return `<button type="button" data-clear-filter="${el.name}" aria-label="Remove ${labels[el.name]} filter">${labels[el.name]}: ${escapeHTML(value)} <i class="fas fa-xmark" aria-hidden="true"></i></button>`;
  }).join('');
  $$('[data-clear-filter]').forEach(b=>b.addEventListener('click',()=>{
    $('#vehicle-filters').elements[b.dataset.clearFilter].value='';
    if(['start','end'].includes(b.dataset.clearFilter))clearDatePreset();
    clearImage();loadSightings();
  }));
}
function updateResultToolbar() {
  $('#results-summary').textContent=state.imageMode ? `${state.total.toLocaleString()} image-search candidates` : `${state.total.toLocaleString()} matching sightings`;
  $('#review-page').disabled=!state.rows.length;
  renderActiveFilters();
  $$('[data-review-filter]').forEach(b=>b.setAttribute('aria-pressed',String(!state.imageMode && b.dataset.reviewFilter===$('#vehicle-filters [name=review]').value)));
}
function setView(view) {
  const selected=view==='list'?'list':'grid';
  $('#sighting-results').classList.toggle('results-list',selected==='list');
  $$('[data-view]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===selected)));
  try {localStorage.setItem('vas-vehicle-view',selected);} catch (_) { /* preferences are optional */ }
}
function clearDatePreset() {$$('[data-range]').forEach(b=>b.setAttribute('aria-pressed','false'));}
function localDateInput(date) {return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);}

function bindCards() {
  $$('[data-sighting]').forEach(button=>button.addEventListener('click',()=>openReview(state.rows.findIndex(r=>r.id===button.dataset.sighting))));
}
function renderSightings() {
  updateResultToolbar();
  $('#sighting-results').innerHTML = state.rows.length ? `<div class="vehicle-grid">${state.rows.map(sightingCard).join('')}</div>` : empty('No sightings in this view','Adjust the date, plate, or camera filters. Unreadable plates still appear as vehicle evidence.');
  bindCards();
  $('#sighting-page').textContent = `${state.total.toLocaleString()} sightings · Page ${state.page} of ${Math.max(1,Math.ceil(state.total/24)).toLocaleString()}`;
  $('#sighting-prev').disabled = state.page <= 1;
  $('#sighting-next').disabled = state.page*24 >= state.total;
}
async function loadSightings() {
  const ticket = ++state.request;
  const query = filters(); query.set('page',state.page);
  $('#sighting-results').setAttribute('aria-busy','true');
  $('#review-page').disabled=true;
  try {
    const data = await api('/sightings?' + query);
    if (ticket !== state.request || $('#sighting-dialog').open) return;
    state.rows = data.items; state.total = data.total;
    const labels = [['Matching sightings','total','fa-layer-group'],['Operator confirmed','confirmed','fa-circle-check'],['Awaiting review','pending','fa-clock'],['Unreadable plates','unreadable','fa-eye-slash']];
    $('#vehicle-stats').innerHTML = labels.map(([name,key,icon])=>`<div><div class="stat-top"><span>${name}</span><i class="fas ${icon}" aria-hidden="true"></i></div><strong>${Number(data.stats[key] || 0).toLocaleString()}</strong></div>`).join('');
    renderSightings();
  } catch (error) {message(error.message,true);} finally {if(ticket===state.request) $('#sighting-results').removeAttribute('aria-busy');}
}
async function loadKnown() {
  const ticket=++state.knownRequest;
  const form = new FormData($('#known-search'));
  try {
    const data = await api('/known?' + new URLSearchParams({q:form.get('q') || '', archived:form.has('archived'), page:state.knownPage}));
    if(ticket!==state.knownRequest) return;
    state.knownTotal = data.total;
    $('#known-results').innerHTML = data.items.length ? data.items.map(v=>`<button type="button" class="vehicle-card reference-card" data-known="${v.id}">${v.photo_url ? `<img loading="lazy" src="${v.photo_url}?v=${v.version}" alt="${escapeHTML(v.name)}">` : '<span class="no-photo">No reference photo</span>'}<div class="card-body"><div class="plate-row"><span class="plate-label" dir="auto">${escapeHTML(v.plate)}</span><span class="plate-country">${escapeHTML(v.country)}</span></div><h3>${escapeHTML(v.name)}</h3><p>${escapeHTML([v.make,v.model,v.year].filter(Boolean).join(' · ') || 'Specifications not added')}</p><p>${escapeHTML(v.color || 'Color not added')}${v.archived?' · Archived':''}</p>${ownerSummary(v.owners)}<div class="card-footer"><span>${v.wanted&&!v.archived?'⚑ Wanted · Alerts enabled':'Reference vehicle'}</span><span>View details <i class="fas fa-arrow-right" aria-hidden="true"></i></span></div></div></button>`).join('') : empty('Build your reference register','Add a known car with its plate, specifications, and a clear reference photo.');
    $$('[data-known]').forEach(button=>button.addEventListener('click',()=>openKnown(button.dataset.known)));
    $('#known-page').textContent=`${data.total.toLocaleString()} references · Page ${state.knownPage}`;
    $('#known-prev').disabled=state.knownPage<=1; $('#known-next').disabled=state.knownPage*24>=data.total;
  } catch(error) {message(error.message,true);}
}
function showDialog(id) { const dialog=$('#'+id); if(!dialog.open) dialog.showModal(); }
function setReviewImage(kind, override=null) {
  const row=state.review; if(!row) return;
  const url=override || ({vehicle:row.image_url, plate:row.plate_url, scene:row.scene_url})[kind];
  $('#review-image').hidden=!url; $('#review-image-link').hidden=!url;
  if(!url) {$('#review-image').removeAttribute('src');$('#review-image-link').removeAttribute('href');$('#image-dimensions').textContent=row.images_expired_at?'Images expired · Plate history retained':'Image unavailable';message(row.images_expired_at?'Captured images expired under the retention policy. Plate text and review history are preserved.':'No plate crop is available for this sighting.',false,'#review-message'); return;}
  $('#image-dimensions').textContent='Loading image…';
  $$('[data-image-kind]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.imageKind===kind)));
  $('#review-image').src=url; $('#review-image-link').href=url;
}
function setReferences(references, selected='') {
  state.references=references;
  $('#review-form select[name=known_vehicle_id]').innerHTML='<option value="">No reference association</option>'+references.map(v=>`<option value="${v.id}">${escapeHTML(v.name+' · '+v.plate)}</option>`).join('');
  $('#review-form select[name=known_vehicle_id]').value=selected;
  renderReference();
}
function renderReference() {
  const id=$('#review-form select[name=known_vehicle_id]').value;
  const reference=state.references.find(r=>r.id===id);
  $('#review-reference').innerHTML=reference ? `${reference.photo_url ? `<img src="${reference.photo_url}?v=${reference.version}" alt="Known car reference">`:''}<p class="small">${escapeHTML([reference.make,reference.model,reference.color].filter(Boolean).join(' · '))}</p>${ownerSummary(reference.owners)}` : '';
}
async function openReview(index, keepMessage=false) {
  if(reviewDirty && !keepMessage && !window.confirm('Discard unsaved review edits and open another sighting?'))return;
  if(index<0 || index>=state.rows.length || state.busy) return;
  const ticket=++state.reviewRequest;
  state.reviewIndex=index; const id=state.rows[index].id;
  state.review=null; showDialog('sighting-dialog');
  $('#review-form').reset(); delete $('#review-form').dataset.state; if(!keepMessage) message('',false,'#review-message');
  $('#sighting-title').textContent='Loading sighting…';
  $$('#review-form button, [form=review-form]').forEach(b=>b.disabled=true);
  try {
    const row=await api('/sightings/'+id);
    if(ticket!==state.reviewRequest) return;
    let references=row.reference_candidates;
    if(row.known_vehicle_id && !references.some(v=>v.id===row.known_vehicle_id)) references=[await api('/known/'+row.known_vehicle_id),...references];
    if(ticket!==state.reviewRequest) return;
    state.review=row; ocrEditing=false;reviewDirty=false;pendingOcrUpdate=null;renderOcrFields(row);
    $('#sighting-title').textContent=row.plate || 'Vehicle without a readable plate';
    $('#review-meta').innerHTML=`<p class="review-camera">${escapeHTML(cameraName(row.pipeline_id))} · ${escapeHTML(row.vehicle_type)}</p>${captureFields(row.captured_at)}<p class="crossing-direction" data-direction="${escapeHTML(row.crossing_direction || 'not-recorded')}">${escapeHTML(crossingLabel(row))}</p>`;
    $('#review-state').textContent=stateLabel(row.review_state);
    $('#review-state').dataset.state=row.review_state;
    $('#review-form').dataset.state=row.review_state;
    $('[data-image-kind=plate]').disabled=!row.plate_url;
    $('#review-form input[name=plate]').value=row.effective_plate ?? row.plate ?? '';
    $('#review-form input[name=country]').value=row.country;
    setReferences(references,row.known_vehicle_id || ''); setReviewImage('vehicle');
    $('#retry-vehicle').hidden=row.processing_state!=='failed'||!!row.images_expired_at;
    $('#review-position').textContent=`${index+1} of ${state.rows.length} in this view`;
    $('#review-prev').disabled=index===0; $('#review-next').disabled=index===state.rows.length-1;
    renderReviewEvidence(row);
  } catch(error) {if(ticket===state.reviewRequest) message(error.message,true,'#review-message');} finally {if(ticket===state.reviewRequest){$$('#review-form button, [form=review-form]').forEach(b=>b.disabled=!state.review);ocrButtons();}}
}
async function decide(decision, correction=false) {
  if(!state.review || state.busy) return;
  state.busy=true; $$('#review-form button, [form=review-form]').forEach(b=>b.disabled=true);
  const form=new FormData($('#review-form'));
  const body={version:state.review.version,decision,ocr_edit:correction,plate:(correction?$('#edited-ocr').value:form.get('plate')) || null,country:form.get('country'),known_vehicle_id:form.get('known_vehicle_id') || null,note:form.get('note')};
  try {
    const updated=await api('/sightings/'+state.review.id+'/review',{method:'POST',body:JSON.stringify(body)});
    ocrEditing=false;reviewDirty=false;pendingOcrUpdate=null;
    state.rows[state.reviewIndex]={...state.rows[state.reviewIndex],...updated}; state.review={...state.review,...updated};
    message('Review saved. '+(state.reviewIndex+1<state.rows.length ? 'Next sighting is ready.' : 'You reached the end of this view. The review remains open.'),false,'#review-message');
    state.busy=false;
    await openReview(correction?state.reviewIndex:Math.min(state.reviewIndex+1,state.rows.length-1),true);
    if(correction)message('OCR correction saved. Plate review confirmed; vehicle identity remains a separate decision.',false,'#review-message');
  } catch(error) {message(error.message,true,'#review-message');} finally {state.busy=false; $$('#review-form button, [form=review-form]').forEach(b=>b.disabled=false);ocrButtons();}
}
async function openKnown(id=null) {
  if(state.knownBusy || ownerEnrollment)return;
  ownerLoading=Boolean(id);resetOwners();
  const ticket=++state.knownModalRequest;
  $('#known-form button[type=submit]').disabled=Boolean(id);
  message('',false,'#known-message'); $('#known-form').reset(); state.known=null;
  $('#known-photo-preview').hidden=true; $('#person-section').hidden=true; showDialog('known-dialog');
  $('#known-title').textContent=id?'Loading reference…':'Add known car';
  try {
    if(id) {const record=await api('/known/'+id); if(ticket!==state.knownModalRequest) return; state.known=record; populateKnown();}
  } catch(error) {if(ticket===state.knownModalRequest) message(error.message,true,'#known-message');} finally {if(ticket===state.knownModalRequest) {ownerLoading=false;$('#known-form button[type=submit]').disabled=Boolean(id && !state.known);}}
}
function hasVehicleDraft() {
  if(!state.known)return false;
  const v=state.known;
  if(['name','plate','country','make','model','color','year','notes'].some(k=>$('#known-form [name='+k+']').value!==String(v[k] ?? '')))return true;
  return $('#known-form [name=wanted]').checked!==!!v.wanted || $('#known-form [name=archived]').checked!==v.archived || $('#known-form [name=photo]').files.length>0 ||
    JSON.stringify(ownerSelection.map(p=>p.id).sort())!==JSON.stringify((v.owners || []).map(p=>p.id).sort());
}
function requireSavedVehicle() {
  if(state.knownBusy || ownerLoading || hasVehicleDraft()) {
    message('Save vehicle changes before editing other person associations.',true,'#known-message');return false;
  }
  return true;
}

function populateKnown() {
  const v=state.known; if(!v) return;
  $('#known-title').textContent=v.name;
  resetOwners(v.owners || []);
  for(const field of ['name','plate','country','make','model','color','year','notes']) $('#known-form [name='+field+']').value=v[field] ?? '';
  $('#known-form [name=archived]').checked=v.archived;
  $('#known-form [name=wanted]').checked=!!v.wanted;
  $('#known-photo-preview').hidden=!v.photo_url;
  if(v.photo_url) $('#known-photo-preview').src=v.photo_url+'?v='+v.version;
  $('#person-section').hidden=false;
  $('#person-links').innerHTML=(v.people || []).map(p=>`<div class="person-link"><div><strong>${escapeHTML(p.name)}</strong><p>${escapeHTML(p.relationship_type.replaceAll('_',' '))} · ${p.active?'Reviewed association':'Revoked'}</p><p>${escapeHTML(p.evidence)}</p></div>${p.active && p.relationship_type!=='registered_owner'?`<button type="button" data-revoke="${p.id}">Revoke</button>`:''}</div>`).join('') || '<p class="muted">No person associations recorded.</p>';
  $$('[data-revoke]').forEach(b=>b.addEventListener('click',async()=>{if(!requireSavedVehicle())return;try {await api(`/known/${v.id}/people/${b.dataset.revoke}/revoke`,{method:'POST'}); state.known=await api('/known/'+v.id); populateKnown();} catch(error){message(error.message,true,'#known-message');}}));
}
async function saveKnown(event) {
  event.preventDefault(); if(state.knownBusy)return;
  if(ownerLoading || ownerEnrollment){message('Wait for the person details to finish loading before saving.',true,'#known-message');return;}
  state.knownBusy=true;ownerSearchRevision++;
  const controls=$$('#known-dialog input, #known-dialog select, #known-dialog textarea, #known-dialog button');
  const disabled=controls.map(el=>el.disabled);
  // Capture the form before disabling fields (disabled fields are omitted by FormData).
  const form=new FormData($('#known-form'));controls.forEach(el=>el.disabled=true);
  let saved=false;
  try {
    const body={owner_ids:ownerSelection.map(p=>p.id)};
    for(const key of ['name','plate','country','make','model','color','notes']) body[key]=form.get(key) || null;
    body.year=form.get('year') ? Number(form.get('year')) : null; body.archived=form.has('archived'); body.wanted=form.has('wanted');
    if(state.known) body.version=state.known.version;
    const result=await api('/known'+(state.known?'/'+state.known.id:''),{method:state.known?'PUT':'POST',body:JSON.stringify(body)});
    state.known={...state.known,...result};saved=true;
    const photo=form.get('photo');
    if(photo && photo.size) {
      const upload=new FormData(); upload.append('photo',photo); upload.append('version',state.known.version);
      state.known={...state.known,...await api('/known/'+state.known.id+'/photo',{method:'POST',body:upload})};
      $('#known-form [name=photo]').value='';
    }
    state.known=await api('/known/'+state.known.id); populateKnown(); message('Vehicle and owner links saved.',false,'#known-message'); await loadKnown();
  } catch(error) {message((saved?'Vehicle and owner links were saved. The photo or refresh step failed: ':'')+error.message,true,'#known-message');} finally {state.knownBusy=false;controls.forEach((el,i)=>el.disabled=disabled[i]);}
}
async function imageSearch(file) {
  if(!file) return;
  if(file.size>20*1024*1024) {message('Choose an image up to 20 MB.',true); return;}
  const ticket=++state.request; const body=new FormData(); body.append('photo',file);
  const query=filters();
  message('Searching the vehicle image…'); $('#car-image-search').disabled=true;
  try {
    const data=await api('/search/image?'+query,{method:'POST',body}); if(ticket!==state.request) return;
    state.imageMode=true; state.rows=[...data.plate_matches,...data.possible_matches]; state.total=state.rows.length;
    if(state.imageUrl) URL.revokeObjectURL(state.imageUrl); state.imageUrl=URL.createObjectURL(file);
    $('#query-preview').hidden=false; $('#query-preview').innerHTML=`<img src="${state.imageUrl}" alt="Search reference car"><div><strong>${escapeHTML(file.name)}</strong><p class="muted small">${escapeHTML(data.note)}</p></div>`;
    $('#clear-image-search').hidden=false;
    $('#sighting-results').innerHTML=`<div class="result-heading"><h2>Plate-text matches</h2><span>OCR text agrees; review still required</span></div>${data.plate_matches.length?`<div class="vehicle-grid">${data.plate_matches.map(sightingCard).join('')}</div>`:empty('No plate-text matches','Appearance candidates are listed below, including sightings without readable plates.')}<div class="result-heading"><h2>Possible appearance matches</h2><span>Ranked visually · not confirmed identity</span></div>${data.possible_matches.length?`<div class="vehicle-grid">${data.possible_matches.map(sightingCard).join('')}</div>`:empty('No indexed appearance matches','New captures may still be processing.')}`;
    bindCards(); updateResultToolbar(); $('#vehicle-stats').hidden=true; $('.overview-caption').hidden=true; $('#sighting-page').textContent=`${state.total} image-search candidates`; $('#sighting-prev').disabled=true; $('#sighting-next').disabled=true;
    message('Image search complete. Review the images before confirming a match.');
  } catch(error) {message(error.message,true);} finally {$('#car-image-search').disabled=false;}
}
function clearImage() {$('#vehicle-stats').hidden=false; $('.overview-caption').hidden=false; state.imageMode=false; state.request++; $('#query-preview').hidden=true; $('#clear-image-search').hidden=true; $('#car-image-search').value=''; if(state.imageUrl){URL.revokeObjectURL(state.imageUrl);state.imageUrl=null;} state.page=1;}
function syncStatus(status) {
  const labels={current:'VMS settings synced',delayed:'Camera sync delayed',waiting:'Waiting for VMS sync',error:'Camera status unavailable'};
  $('#sync-badge').dataset.status=status;
  $('#sync-badge-text').textContent=labels[status] || labels.waiting;
}
function renderPipelines() {
  const data=state.pipelineData; if(!data) return;
  const status=data.sync?.status || 'waiting';
  const note=status==='current'?'Settings synchronized from VMS. Changes normally appear within 15 seconds.':status==='delayed'?'Synchronization is delayed. Showing the last applied VMS settings.':status==='error'?'Camera status could not be refreshed. Showing the last received settings.':'Waiting for VMS configuration synchronization.';
  const query=$('#pipeline-search').value.trim().toLocaleLowerCase(), mode=$('#pipeline-mode').value;
  const rows=data.items.filter(p=>(!query || p.name.toLocaleLowerCase().includes(query)) && (mode==='all' || (mode==='vehicle' && ['plates','vehicles','mixed'].includes(p.vms_purpose)) || (mode==='faces' && p.vms_purpose==='faces') || (mode==='off' && !['plates','vehicles','mixed','faces'].includes(p.vms_purpose))));
  const modeNames={faces:'Faces',plates:'Plates',vehicles:'Vehicles',mixed:'Mixed',legacy:'General'};
  const paths={plates:'Plate crop → OCR',vehicles:'Vehicle → plate → OCR',both:'Vehicle & plate crops'};
  const enabled=data.items.filter(p=>p.enabled).length;
  $('#pipeline-count').textContent=`${rows.length} of ${data.items.length} cameras · ${enabled} accepting vehicle or plate events`;
  $('#pipeline-settings').innerHTML=`<div class="sync-notice" data-status="${escapeHTML(status)}" role="status"><i class="fas ${status==='current'?'fa-circle-check':'fa-circle-info'}" aria-hidden="true"></i><span>${escapeHTML(note)}</span></div>`+(rows.length?`<div class="pipeline-table-wrap"><table class="pipeline-table"><caption class="sr-only">Camera processing settings synchronized from VMS. Worker status refers to OCR availability, not camera connectivity.</caption><thead><tr><th scope="col">Camera</th><th scope="col">Purpose</th><th scope="col">Plate reading</th><th scope="col">OCR worker</th></tr></thead><tbody>${rows.map(p=>{
    const face=p.vms_purpose==='faces';
    const worker=p.enabled?(data.processing_enabled?p.worker_status:'disabled'):'not_applicable';
    const workerLabel=worker==='not_applicable'?'Not used':worker==='ready'?'Ready':worker==='disabled'?'Disabled':worker==='unavailable'?'Unavailable':(worker || 'Unknown');
    return `<tr><td><span class="camera-name"><i class="fas fa-video" aria-hidden="true"></i>${escapeHTML(p.name)}</span></td><td><span class="camera-mode" data-purpose="${escapeHTML(p.vms_purpose)}">${escapeHTML(modeNames[p.vms_purpose] || 'Not assigned')}</span><span class="cell-note">${escapeHTML(face?'Face recognition':p.enabled?'Accepting events':p.vms_purpose==='legacy'?'Vehicle processing off':p.configuration_note || 'Vehicle processing off')}</span></td><td>${escapeHTML(face?'Not needed for faces':p.effective_ocr || 'Not in use')}${p.enabled?`<span class="cell-note">${escapeHTML(paths[p.processing_purpose] || '')}</span>`:''}</td><td><span class="worker-state" data-state="${escapeHTML(worker)}">${escapeHTML(workerLabel)}</span></td></tr>`;
  }).join('')}</tbody></table></div>`:empty(data.items.length?'No cameras match your filters':'No registered cameras',data.items.length?'Try another camera name or processing mode.':'Configure your camera pipeline in VMS.'));
}
async function loadPipelines() {
  try {
    const data=await api('/pipelines'); state.pipelines=data.items; state.pipelineData=data;
    const select=$('#camera-filter'), existing=select.value;
    const options='<option value="">All cameras</option>'+data.items.map(p=>`<option value="${escapeHTML(p.pipeline_id)}">${escapeHTML(p.name)}</option>`).join('');
    if(select.innerHTML!==options){select.innerHTML=options;select.value=existing;}
    syncStatus(data.sync?.status || 'waiting'); renderPipelines();
  } catch(error) {
    syncStatus('error');
    if(state.pipelineData){state.pipelineData={...state.pipelineData,sync:{...state.pipelineData.sync,status:'error'}};renderPipelines();}
    else {$('#pipeline-count').textContent='Status unavailable';$('#pipeline-settings').innerHTML=empty('Camera status unavailable','Use Refresh to try again. Your saved configuration has not changed.');}
    throw error;
  }
}
function activateTab(tab, focus=false) {
  $$('[data-tab]').forEach(b=>{const selected=b.dataset.tab===tab;b.setAttribute('aria-selected',String(selected));b.tabIndex=selected?0:-1;if(selected && focus)b.focus();});
  for(const name of ['sightings','known','pipelines']) $('#'+name+'-panel').hidden=name!==tab;
  if(tab==='known') loadKnown();
}
async function refreshWorkspace() {
  const button=$('#refresh-vehicles'); if(button.disabled) return;
  button.disabled=true;button.setAttribute('aria-busy','true');message('');
  try {
    await loadPipelines().catch(error=>message(error.message,true));
    if(!$('#known-panel').hidden) await loadKnown();
    else if(!$('#sightings-panel').hidden) {
      if(state.imageMode) await imageSearch($('#car-image-search').files[0]);
      else await loadSightings();
    }
  } finally {button.disabled=false;button.removeAttribute('aria-busy');}
}
function openExport() {
  const form=$('#export-form');form.reset();message('',false,'#export-message');
  const selectedCamera=$('#vehicle-filters').elements.pipeline_id.value;
  $('#export-all-cameras').checked=!selectedCamera;
  $('#export-cameras').innerHTML=state.pipelines.map(p=>`<label class="inline-check"><input type="checkbox" name="pipeline_ids" value="${escapeHTML(p.pipeline_id)}" ${p.pipeline_id===selectedCamera?'checked':''}> ${escapeHTML(p.name)}</label>`).join('');
  const syncCameras=()=>{$$('#export-cameras input').forEach(input=>input.disabled=$('#export-all-cameras').checked);};
  $('#export-all-cameras').onchange=syncCameras;syncCameras();
  for(const name of ['plate','start','end','vehicle_type']) form.elements[name].value=$('#vehicle-filters').elements[name].value;
  const zone='Asia/Beirut';
  $('#export-timezone').innerHTML=[...new Set([zone,'Asia/Beirut','UTC'])].map(z=>`<option value="${escapeHTML(z)}">${escapeHTML(z)}</option>`).join('');
  $('#export-scope').textContent=state.imageMode?'Scope: current image-search candidates, narrowed by the filters below.':'Scope: all matching sightings across every page. Readability, review, and processing filters from the browser are replaced by the export scope you choose.';
  showDialog('export-dialog');
}
async function downloadExport(event) {
  event.preventDefault();
  const form=event.currentTarget,data=new FormData(form),columns=data.getAll('columns');
  if(!columns.length){message('Select at least one report column.',true,'#export-message');return;}
  if(data.get('start') && data.get('end') && data.get('start')>data.get('end')){message('From must precede To.',true,'#export-message');return;}
  const query=new URLSearchParams();
  for(const name of ['plate','start','end','vehicle_type','report_timezone','scope']) {
    const value=data.get(name);if(value)query.set(name,['start','end'].includes(name)?new Date(value).toISOString():value);
  }
  if(!$('#export-all-cameras').checked) {
    const cameras=data.getAll('pipeline_ids');
    if(!cameras.length){message('Select at least one camera or choose All cameras.',true,'#export-message');return;}
    cameras.forEach(id=>query.append('pipeline_ids',id));
  }
  columns.forEach(c=>query.append('columns',c));
  query.set('require_plate_crop',String(data.has('require_plate_crop')));
  if(state.imageMode) {
    if(!state.rows.length){message('No image-search candidates to export.',true,'#export-message');return;}
    state.rows.forEach(r=>query.append('ids',r.id));
  }
  const button=$('#export-form button[type=submit]');button.disabled=true;
  message('Preparing all matching report rows…',false,'#export-message');
  try {
    const response=await fetch('/api/vehicles/export.'+(data.get('format')==='csv'?'csv':'xlsx')+'?'+query,{credentials:'include'});
    if(!response.ok){let detail='Export failed ('+response.status+').';try{const error=await response.json();if(typeof error.detail==='string')detail=error.detail;}catch(_){}throw new Error(detail);}
    const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
    link.href=url;link.download='vehicle-sightings.'+(data.get('format')==='csv'?'csv':'xlsx');link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    message('Vehicle report downloaded.',false,'#export-message');
  } catch(error){message(error.message,true,'#export-message');} finally{button.disabled=false;}
}
function debounce(callback, ms=350) {let timer;return(...args)=>{clearTimeout(timer);timer=setTimeout(()=>callback(...args),ms);};}

document.addEventListener('DOMContentLoaded',async()=>{
  try {setView(localStorage.getItem('vas-vehicle-view'));} catch (_) {setView('grid');}
  $$('[data-view]').forEach(b=>b.addEventListener('click',()=>setView(b.dataset.view)));
  $('#review-page').addEventListener('click',()=>openReview(0));
  $('#review-image').addEventListener('load',()=>{const im=$('#review-image');$('#image-dimensions').textContent=`${im.naturalWidth} × ${im.naturalHeight} px · Stored image`;});
  $('#review-image').addEventListener('error',()=>{$('#image-dimensions').textContent='Image unavailable';});
  $$('[data-range]').forEach(b=>b.addEventListener('click',()=>{
    const now=new Date(),hours=Number(b.dataset.range);
    $('#vehicle-filters [name=start]').value=b.dataset.range==='all'?'':localDateInput(new Date(now.getTime()-hours*3600000));
    $('#vehicle-filters [name=end]').value=b.dataset.range==='all'?'':localDateInput(now);
    clearDatePreset();b.setAttribute('aria-pressed','true');clearImage();loadSightings();
  }));
  for(const field of ['start','end']) $('#vehicle-filters [name='+field+']').addEventListener('input',clearDatePreset);
  $('#time-note').textContent=`Capture times shown in ${Intl.DateTimeFormat().resolvedOptions().timeZone}.`;
  $$('[data-tab]').forEach(b=>b.addEventListener('click',()=>activateTab(b.dataset.tab)));
  $('.vehicle-tabs').addEventListener('keydown',e=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
    const tabs=$$('[data-tab]'),index=tabs.indexOf(document.activeElement);if(index<0)return;
    e.preventDefault(); const next=e.key==='Home'?0:e.key==='End'?tabs.length-1:(index+(e.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;
    activateTab(tabs[next].dataset.tab,true);
  });
  $('#refresh-vehicles').addEventListener('click',refreshWorkspace);
  $('#pipeline-search').addEventListener('input',renderPipelines);
  $('#pipeline-mode').addEventListener('change',renderPipelines);
  $$('[data-review-filter]').forEach(b=>b.addEventListener('click',()=>{$('#vehicle-filters [name=review]').value=b.dataset.reviewFilter;clearImage();loadSightings();}));
  $$('[data-close]').forEach(b=>b.addEventListener('click',()=>{if(b.dataset.close==='known-dialog' && state.knownBusy)return;$('#'+b.dataset.close).close();}));
  $('#known-dialog').addEventListener('cancel',e=>{if(state.knownBusy)e.preventDefault();});
  $('#known-dialog').addEventListener('close',()=>{
    if(ownerEnrollment?.suspended)return;
    if(ownerEnrollment){ownerEnrollment=null;window.closeUploadModal?.();}
    state.knownModalRequest++;ownerSearchRevision++;ownerLoading=false;
  });
  $('#owner-search').addEventListener('input',()=>{ownerSearchRevision++;$('#owner-results').replaceChildren();});
  $('#owner-search').addEventListener('input',debounce(searchOwners));
  $('#owner-add-person').addEventListener('click',addOwnerPerson);
  $('#sighting-dialog').addEventListener('close',()=>{if(!state.imageMode)loadSightings();});
  $('#vehicle-filters').addEventListener('invalid',()=>{$('.advanced-filters').open=true;},true);
  $('#vehicle-filters').addEventListener('submit',e=>{e.preventDefault();clearImage();loadSightings();});
  $('#reset-filters').addEventListener('click',()=>{$('#vehicle-filters').reset();clearDatePreset();$('[data-range=all]').setAttribute('aria-pressed','true');clearImage();loadSightings();});
  $('#known-search').addEventListener('submit',e=>{e.preventDefault();state.knownPage=1;loadKnown();});
  $('#new-car').addEventListener('click',()=>openKnown()); $('#known-form').addEventListener('submit',saveKnown);
  for(const [id,delta] of [['sighting-prev',-1],['sighting-next',1]]) $('#'+id).addEventListener('click',()=>{state.page+=delta;loadSightings();});
  for(const [id,delta] of [['known-prev',-1],['known-next',1]]) $('#'+id).addEventListener('click',()=>{state.knownPage+=delta;loadKnown();});
  $('#review-prev').addEventListener('click',()=>openReview(state.reviewIndex-1)); $('#review-next').addEventListener('click',()=>openReview(state.reviewIndex+1));
  $$('[data-image-kind]').forEach(b=>b.addEventListener('click',()=>setReviewImage(b.dataset.imageKind)));
  $('#review-form').addEventListener('submit',e=>{e.preventDefault();decide('confirm');});
  $('#reject-car').addEventListener('click',()=>decide('reject')); $('#unreadable-plate').addEventListener('click',()=>decide('unreadable'));
  $('#retry-vehicle').addEventListener('click',async()=>{if(!state.review)return;try{await api('/sightings/'+state.review.id+'/retry',{method:'POST'});message('Processing retry queued.',false,'#review-message');await openReview(state.reviewIndex,true);}catch(error){message(error.message,true,'#review-message');}});
  $('#review-form select[name=known_vehicle_id]').addEventListener('change',renderReference);
  $('#review-form input[name=plate]').addEventListener('input',debounce(async()=>{const id=state.review?.id,q=$('#review-form input[name=plate]').value;if(!id || q.length<2)return;try{const data=await api('/known?q='+encodeURIComponent(q));if(state.review?.id===id && $('#review-form input[name=plate]').value===q)setReferences(data.items,$('#review-form select[name=known_vehicle_id]').value);}catch(error){message(error.message,true,'#review-message');}}));
  $('#person-search').addEventListener('input',debounce(async()=>{const q=$('#person-search').value;if(q.length<2)return;try{const data=await api('/people?q='+encodeURIComponent(q));if($('#person-search').value!==q)return;$('#person-link-form select[name=identity_id]').innerHTML='<option value="">Select person</option>'+data.items.map(p=>`<option value="${p.id}">${escapeHTML(p.name)}${p.person_code?' · '+escapeHTML(p.person_code):''}</option>`).join('');}catch(error){message(error.message,true,'#known-message');}}));
  $('#person-link-form').addEventListener('submit',async e=>{e.preventDefault();if(!state.known || !requireSavedVehicle())return;try{const body=Object.fromEntries(new FormData(e.currentTarget));await api('/known/'+state.known.id+'/people',{method:'POST',body:JSON.stringify(body)});state.known=await api('/known/'+state.known.id);populateKnown();e.target.reset();message('Reviewed association saved.',false,'#known-message');}catch(error){message(error.message,true,'#known-message');}});
  $('#known-form input[name=photo]').addEventListener('change',e=>{const file=e.target.files[0];if(!file)return;const preview=$('#known-photo-preview');if(preview.dataset.localUrl)URL.revokeObjectURL(preview.dataset.localUrl);preview.dataset.localUrl=URL.createObjectURL(file);preview.src=preview.dataset.localUrl;preview.hidden=false;});
  $('#car-image-search').addEventListener('change',e=>imageSearch(e.target.files[0])); $('#clear-image-search').addEventListener('click',()=>{clearImage();loadSightings();});
  $('#export-vehicles').addEventListener('click',openExport);
  $('#export-form').addEventListener('submit',downloadExport);
  $('#sighting-dialog').addEventListener('keydown',e=>{if(['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName))return;if(e.key==='ArrowRight'){e.preventDefault();openReview(state.reviewIndex+1);}if(e.key==='ArrowLeft'){e.preventDefault();openReview(state.reviewIndex-1);}});
  try {await loadPipelines();} catch(error){message(error.message,true);}
  await loadSightings();
  initLiveOcr();
  const alertSighting=new URLSearchParams(location.search).get('sighting');if(alertSighting)await window.openVehicleAlertSighting(alertSighting);
  setInterval(()=>{if(!document.hidden) loadPipelines().catch(()=>{});},15000);
});

window.openVehicleAlertSighting = async function(id) {
  if(!/^[0-9a-f-]{36}$/i.test(id))return;
  try {const row=await api('/sightings/'+id);let i=state.rows.findIndex(r=>r.id===id);if(i<0){state.rows.push(row);i=state.rows.length-1;}await openReview(i);} catch(e){message(e.message,true);}
};


// The database version remains the edit baseline until the operator explicitly reconciles.
let ocrEditing=false,reviewDirty=false,pendingOcrUpdate=null,ocrRefreshBusy=false;
function ocrButtons(){
  if(!document.querySelector('#edit-ocr'))return;
  $('#edit-ocr').hidden=ocrEditing;$('#save-ocr').hidden=!ocrEditing;$('#cancel-ocr').hidden=!ocrEditing;
  $('#edited-ocr').readOnly=!ocrEditing;
  const confirm=$('#sighting-dialog button[type=submit]');
  if(confirm)confirm.disabled=state.busy||ocrEditing||!state.review||String(state.review.effective_plate??state.review.plate??'').length>64;
}
function renderOcrFields(row,keepDraft=false){
  $('#original-ocr').value=row.original_ocr ?? row.plate_candidates?.[0]?.ocr_raw_text ?? '';
  if(!keepDraft)$('#edited-ocr').value=row.edited_ocr || '';
  $('#ocr-status').textContent=row.processing_state==='pending'?'OCR pending':row.processing_state==='processing'?'Reading plate…':row.processing_state==='failed'?'OCR processing failed':row.correction_status==='manually_corrected'?'Manually Corrected':row.review_state==='confirmed'?'Operator-confirmed plate':row.original_ocr?'OCR — awaiting review':'No text recognized';
  $('#ocr-modified').textContent=row.modified_at?`Modified by ${row.modified_by || 'Authorized user'} · ${timeLabel(row.modified_at)}`:'';
  $('#review-form input[name=plate]').value=row.effective_plate ?? row.plate ?? '';
  if(!keepDraft)$('#ocr-conflict').hidden=true;
  ocrButtons();
}
function beginOcrEdit(){
  if(!state.review||state.busy)return;
  ocrEditing=true;reviewDirty=true;
  $('#edited-ocr').value=state.review.edited_ocr ?? state.review.effective_plate ?? state.review.plate ?? state.review.original_ocr ?? '';
  ocrButtons();$('#edited-ocr').focus();
}
async function refreshLiveOcr(){
  if(ocrRefreshBusy||document.hidden||state.busy)return;
  ocrRefreshBusy=true;
  try{
    if($('#sighting-dialog').open&&state.review){
      const id=state.review.id,ticket=state.reviewRequest;
      const row=await api('/sightings/'+id);
      if(!state.review||state.review.id!==id||state.reviewRequest!==ticket||state.busy)return;
      if(row.version!==state.review.version){
        if(reviewDirty||ocrEditing){pendingOcrUpdate=row;renderOcrFields(row,true);$('#ocr-conflict-text').textContent=`This sighting changed. Latest effective plate: ${row.effective_plate ?? row.plate ?? 'No plate'}. Your unsaved edits are preserved. Compare before saving.`;$('#ocr-conflict').hidden=false;}
        else{
          const scroll=$('.review-scroll').scrollTop,kind=$('[data-image-kind][aria-pressed=true]')?.dataset.imageKind || 'vehicle';
          state.review=row;
          const index=state.rows.findIndex(r=>r.id===row.id);if(index>=0)state.rows[index]={...state.rows[index],...row};
          renderOcrFields(row);renderReviewEvidence(row);
          $('#sighting-title').textContent=row.effective_plate || row.plate || 'Vehicle without a readable plate';
          $('#review-state').textContent=stateLabel(row.review_state);$('#review-state').dataset.state=row.review_state;$('#review-form').dataset.state=row.review_state;
          $('#review-form [name=country]').value=row.country;
          setReferences(row.reference_candidates || [],row.known_vehicle_id || '');
          $('[data-image-kind=plate]').disabled=!row.plate_url;
          $('#retry-vehicle').hidden=row.processing_state!=='failed'||!!row.images_expired_at;
          setReviewImage(kind);$('.review-scroll').scrollTop=scroll;
        }
      }
    }else if(!state.imageMode&&!document.querySelector('dialog[open]'))await loadSightings();
  }catch(_){/* Polling and reconnect recover transient failures without losing local edits. */}
  finally{ocrRefreshBusy=false;}
}
function initLiveOcr(){
  $('#edit-ocr').onclick=beginOcrEdit;
  $('#save-ocr').onclick=()=>decide('confirm',true);
  $('#cancel-ocr').onclick=()=>{ocrEditing=false;$('#edited-ocr').value=state.review?.edited_ocr || '';reviewDirty=!!$('#review-form [name=note]').value || $('#review-form [name=country]').value!==state.review.country || $('#review-form [name=known_vehicle_id]').value!==(state.review.known_vehicle_id || '');ocrButtons();refreshLiveOcr();};
  $('#review-form').addEventListener('input',()=>reviewDirty=true);
  $('#review-form').addEventListener('change',()=>reviewDirty=true);
  $('#ocr-reconcile').onclick=async()=>{
    if(!state.review||state.busy)return;
    const id=state.review.id;
    try{const row=await api('/sightings/'+id);if(state.review?.id!==id)return;
      if(!pendingOcrUpdate||row.version!==pendingOcrUpdate.version){pendingOcrUpdate=row;$('#ocr-conflict-text').textContent=`The record changed again. Latest effective plate: ${row.effective_plate ?? row.plate ?? 'No plate'}. Compare and click again to retain your edits.`;return;}
      state.review=row;pendingOcrUpdate=null;renderOcrFields(row,true);$('#ocr-conflict').hidden=true;
      message('Latest version loaded. Your edits are preserved; Save applies them to this version.',false,'#review-message');
    }catch(e){message(e.message,true,'#review-message');}
  };
  window.addEventListener('vehicle-sighting-updated',refreshLiveOcr);
  setInterval(refreshLiveOcr,5000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshLiveOcr();});
}

function renderReviewEvidence(row){
    $('#review-history').innerHTML=row.plate_candidates.map(ocrReadingCard).join('')+row.history.map(h=>`<p>${escapeHTML(timeLabel(h.created_at))} · ${escapeHTML(h.action)}</p>`).join('');
    $$('[data-ocr-suggestion]').forEach(b=>b.addEventListener('click',()=>{ beginOcrEdit();$('#edited-ocr').value=b.dataset.ocrSuggestion; message('Suggestion selected. Compare with the image before confirming.',false,'#review-message'); }));
    $('#plate-candidates').innerHTML=row.plate_candidates.map((p,i)=>`<button type="button" data-plate-candidate="${i}" aria-label="View plate candidate ${i+1}">${p.image_url?`<img src="${p.image_url}" alt="Plate candidate ${i+1}">`:'<span>Image expired</span>'}</button>`).join('');
    $$('[data-plate-candidate]').forEach(b=>b.addEventListener('click',()=>setReviewImage('plate',row.plate_candidates[Number(b.dataset.plateCandidate)].image_url)));
    $('#review-filmstrip').innerHTML=state.rows.map((r,i)=>`<button type="button" data-review-index="${i}" aria-current="${i===index}" aria-label="Review sighting ${i+1}">${r.image_url?`<img src="${r.image_url}" alt="" loading="lazy">`:'<span>Expired</span>'}</button>`).join('');
    $$('[data-review-index]').forEach(b=>b.addEventListener('click',()=>openReview(Number(b.dataset.reviewIndex))));
}
