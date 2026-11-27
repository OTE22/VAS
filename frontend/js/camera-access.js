(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const personId = params.get('person');
  const base = '/api/camera-access';
  const policyLabels = {active: 'Active', paused: 'Paused', monitoring_only: 'Off'};
  const alertLabels = {new: 'New', acknowledged: 'Acknowledged', resolved: 'Resolved', dismissed: 'False recognition'};
  const reasons = {unknown: 'Unknown person', unverifiable: 'No usable face', not_whitelisted: 'Outside allowed list', allowed: 'Allowed person recognized'};
  let cameras = [], person, editor, selected = new Map(), dirty = false, offset = 0;
  let cameraRequest = 0, editorRequest = 0, historyRequest = 0, peopleRequest = 0, peoplePage = 1;
  let tabChosen = params.has('tab');
  const alertsVisible = () => !el('ca-alerts-section').hidden;
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const localTime = value => new Date(value).toLocaleString();
  const cameraUrl = id => base + '/cameras/' + encodeURIComponent(id);

  async function api(url, body, method = 'PUT') {
    const options = {credentials:'same-origin'};
    if (body) Object.assign(options, {method, headers:{'Content-Type':'application/json', 'X-Requested-With':'XMLHttpRequest'}, body:JSON.stringify(body)});
    const response = await fetch(url, options);
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw Error(typeof error.detail === 'string' ? error.detail : 'Request failed (' + response.status + ').');
    }
    return response.json();
  }
  function message(text, editorOnly = false, tone = 'error') {
    const target = el(editorOnly ? 'ca-editor-message' : 'ca-message');
    target.dataset.tone = tone;
    target.textContent = text;
  }
  function showTab(alerts) {
    el('ca-cameras-section').hidden = alerts;
    el('ca-alerts-section').hidden = !alerts;
    el('ca-cameras-tab').setAttribute('aria-pressed', String(!alerts));
    el('ca-alerts-tab').setAttribute('aria-pressed', String(alerts));
    if (alerts) loadHistory(true);
  }
  function renderCameras() {
    const query = el('ca-search').value.trim().toLowerCase();
    const filter = el('ca-filter').value;
    const visible = cameras.filter(c => c.name.toLowerCase().includes(query) && (filter === 'all' || c.status === filter));
    el('ca-matches').textContent = visible.length + ' of ' + cameras.length + ' cameras';
    el('ca-camera-list').innerHTML = visible.map(c => {
      const id = escape(c.pipeline_id);
      const resume = c.status === 'paused' && c.alerts_enabled && Date.parse(c.paused_until) > Date.now();
      const permission = person?.known ? `<button data-grant="${id}">${c.allowed ? 'Remove permission' : 'Allow this person'}</button>` : '';
      return `<article class="ca-row ca-card">
        <div class="ca-row-title"><span class="ca-icon"><i class="fas fa-video" aria-hidden="true"></i></span><h3>${escape(c.name)}</h3></div>
        <div><span class="ca-badge ${escape(c.status)}">${escape(policyLabels[c.status] || c.status)}</span>
        ${resume ? '<small>Resumes ' + escape(localTime(c.paused_until)) + '</small>' : ''}</div>
        <small>${Number(c.allowed_count)} allowed ${c.allowed_count === 1 ? 'person' : 'people'}</small>
        <div class="ca-row-actions">${permission}<button data-history="${id}" aria-label="View alerts for ${escape(c.name)}">View alerts</button><button data-manage="${id}" aria-label="Edit rules for ${escape(c.name)}">Edit rules</button></div>
      </article>`;
    }).join('') || (cameras.length ? '<div class="ca-empty">No cameras match these filters.<button data-clear>Clear filters</button></div>' : '<p class="ca-empty">No cameras have registered in VAS yet.</p>');
  }
  function resetFilters(status = 'all') {
    el('ca-search').value = '';
    el('ca-filter').value = status;
    renderCameras();
  }
  function syncHistoryCameras() {
    const select = el('ca-history-camera');
    const previous = select.selectedOptions[0];
    const options = [['', 'All cameras']];
    const counts = new Map();
    for (const camera of cameras) counts.set(camera.name, (counts.get(camera.name) || 0) + 1);
    for (const camera of cameras) {
      const label = counts.get(camera.name) > 1 ? camera.name + ' · ' + camera.pipeline_id : camera.name;
      options.push([camera.pipeline_id, label]);
    }
    // A camera can leave the directory while an operator is reviewing its history.
    if (previous.value && !options.some(([id]) => id === previous.value)) {
      options.push([previous.value, previous.text]);
    }
    if (select.length === options.length && options.every(([id, name], i) =>
      select.options[i].value === id && select.options[i].text === name)) return;
    select.replaceChildren(...options.map(([id, name]) => new Option(name, id)));
    select.value = previous.value;
  }
  async function load() {
    const request = ++cameraRequest;
    try {
      const [directory, alerts] = await Promise.all([
        api(personId ? base + '/people/' + encodeURIComponent(personId) : base + '/cameras'),
        api(base + '/alerts?status=new&limit=1' + (personId ? '&identity_id=' + encodeURIComponent(personId) : ''))
      ]);
      if (request !== cameraRequest) return;
      cameras = directory.items;
      syncHistoryCameras();
      person = directory.person;
      if (person) {
        el('ca-person').hidden = false;
        el('ca-person-label').textContent = person.known ? 'Permissions for ' + person.name : 'Alert history for ' + (person.name || 'unknown person');
        if (!person.known && !tabChosen) { tabChosen = true; showTab(true); }
      }
      el('ca-count').textContent = cameras.length;
      el('ca-active').textContent = cameras.filter(c => c.status === 'active').length;
      el('ca-alert-count').textContent = alerts.total;
      renderCameras();
    } catch (error) { if (request === cameraRequest) message(error.message); }
  }
  async function toggleGrant(camera, button) {
    const confirmEmpty = camera.enabled && camera.allowed && camera.allowed_count === 1;
    if (confirmEmpty && !confirm('Removing the last person leaves nobody allowed at this camera. Continue?')) return;
    button.disabled = true;
    try {
      await api(base + '/people/' + encodeURIComponent(personId) + '/cameras/' + encodeURIComponent(camera.pipeline_id),
        {version:camera.version, allowed:!camera.allowed, confirm_empty:confirmEmpty});
      await load();
    } catch (error) { message(error.message); }
    finally { button.disabled = false; }
  }
  el('ca-camera-list').onclick = event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.hasAttribute('data-clear')) resetFilters();
    if (button.dataset.history) {
      tabChosen = true;
      offset = 0;
      el('ca-history-camera').value = button.dataset.history;
      el('ca-status').value = 'all';
      showTab(true);
      el('ca-history-camera').focus();
    }
    if (button.dataset.manage) openEditor(button.dataset.manage);
    if (button.dataset.grant) toggleGrant(cameras.find(c => c.pipeline_id === button.dataset.grant), button);
  };

  function updateWarning() {
    const needed = el('ca-enabled').checked && !selected.size;
    el('ca-empty-warning').hidden = !needed;
    if (!needed) el('ca-confirm-empty').checked = false;
  }
  function drawSelected() {
    el('ca-selected-count').textContent = '(' + selected.size + ')';
    el('ca-selected').innerHTML = [...selected.values()].map(p =>
      `<button type="button" data-remove="${escape(p.id)}" aria-label="Remove ${escape(p.name)}">${escape(p.name)}${p.active === false ? ' · inactive' : ''} ×</button>`).join('') || '<small>No people selected.</small>';
    updateWarning();
  }
  async function searchPeople() {
    const request = ++peopleRequest;
    const q = new URLSearchParams({status:'current', page_size:30, page:peoplePage, q:el('ca-person-search').value});
    try {
      const data = await api('/api/admin/known-faces?' + q);
      if (request !== peopleRequest || !el('ca-editor').open) return;
      el('ca-people-results').innerHTML = data.items.map(p =>
        `<label class="ca-person-result"><input type="checkbox" data-person-id="${escape(p.id)}" ${selected.has(p.id) ? 'checked' : ''}>${p.photo_url ? '<img src="' + escape(p.photo_url) + '" alt="">' : ''}<span>${escape(p.display_name)}</span></label>`).join('') || '<small>No Known People match your search.</small>';
      el('ca-people-pagination').hidden = data.total_pages <= 1;
      el('ca-people-prev').disabled = peoplePage <= 1;
      el('ca-people-next').disabled = peoplePage >= data.total_pages;
    } catch (error) { if (request === peopleRequest) message(error.message, true); }
  }
  el('ca-people-results').onchange = event => {
    const box = event.target;
    if (!box.dataset.personId) return;
    if (box.checked) selected.set(box.dataset.personId, {id:box.dataset.personId, name:box.closest('label').textContent.trim()});
    else selected.delete(box.dataset.personId);
    dirty = true;
    drawSelected();
  };
  el('ca-selected').onclick = event => {
    const button = event.target.closest('[data-remove]');
    if (!button) return;
    selected.delete(button.dataset.remove);
    dirty = true;
    drawSelected();
    for (const box of el('ca-people-results').querySelectorAll('input')) box.checked = selected.has(box.dataset.personId);
  };

  async function openEditor(id) {
    const request = ++editorRequest;
    try {
      const camera = await api(cameraUrl(id));
      if (request !== editorRequest) return;
      editor = camera;
      el('ca-form').reset();
      el('ca-advanced').open = false;
      el('ca-editor-title').textContent = camera.name;
      selected = new Map(camera.people.map(p => [p.id,p]));
      el('ca-enabled').checked = camera.enabled;
      el('ca-unknown').checked = camera.alert_unknown;
      el('ca-unverifiable').checked = camera.alert_unverifiable;
      el('ca-wait').value = camera.verification_seconds;
      const timed = camera.alerts_enabled && Date.parse(camera.paused_until) > Date.now();
      el('ca-alert-mode').value = !camera.alerts_enabled ? 'paused' : timed ? 'timed' : 'active';
      el('ca-pause-field').hidden = !timed;
      if (timed) {
        const date = new Date(camera.paused_until);
        el('ca-pause-time').value = new Date(date.getTime() - date.getTimezoneOffset()*60000).toISOString().slice(0,16);
      }
      message('',true);
      dirty = false;
      drawSelected();
      peoplePage = 1;
      el('ca-people-results').textContent = 'Loading people…';
      el('ca-people-pagination').hidden = true;
      if (!el('ca-editor').open) el('ca-editor').showModal();
      document.querySelector('.ca-editor-body').scrollTop = 0;
      searchPeople();
    } catch (error) { message(error.message,el('ca-editor').open); }
  }
  async function save(event) {
    event.preventDefault();
    const mode = el('ca-alert-mode').value;
    let pause = null;
    if (mode === 'timed') {
      const date = new Date(el('ca-pause-time').value);
      if (!(date.getTime() > Date.now())) { message('Choose a future resume time.',true); el('ca-pause-time').focus(); return; }
      pause = date.toISOString();
    }
    if (!el('ca-empty-warning').hidden && !el('ca-confirm-empty').checked) {
      message('Confirm the empty whitelist before saving.',true);
      el('ca-confirm-empty').focus();
      return;
    }
    if (el('ca-save').disabled) return;
    el('ca-save').disabled = true;
    el('ca-reload').disabled = true;
    el('ca-close').disabled = true;
    document.querySelector('.ca-editor-body').inert = true;
    try {
      await api(cameraUrl(editor.pipeline_id), {version:editor.version, enabled:el('ca-enabled').checked,
        alerts_enabled:mode !== 'paused', paused_until:pause, alert_unknown:el('ca-unknown').checked,
        alert_unverifiable:el('ca-unverifiable').checked, verification_seconds:Number(el('ca-wait').value),
        identity_ids:[...selected.keys()], confirm_empty:el('ca-confirm-empty').checked});
      dirty = false;
      el('ca-editor').close();
      message('Saved permissions for ' + editor.name + '.',false,'success');
      await load();
    } catch (error) { message(error.message + ' Your edits are still here.',true); }
    finally {
      el('ca-save').disabled = false;
      el('ca-reload').disabled = false;
      el('ca-close').disabled = false;
      document.querySelector('.ca-editor-body').inert = false;
    }
  }
  async function loadHistory(changedView = false) {
    const request = ++historyRequest;
    const q = new URLSearchParams({status:el('ca-status').value,limit:30,offset});
    const camera = el('ca-history-camera');
    if (camera.value) q.set('pipeline_id', camera.value);
    if (personId) q.set('identity_id',personId);
    const list = el('ca-alert-list');
    const summary = el('ca-history-summary');
    if (changedView) {
      list.replaceChildren();
      summary.textContent = 'Loading alert history…';
      el('ca-prev').disabled = el('ca-next').disabled = true;
      el('ca-page-label').textContent = '';
    }
    try {
      const data = await api(base + '/alerts?' + q);
      if (request !== historyRequest) return;
      if (offset && offset >= data.total) {
        offset = Math.max(0, (Math.ceil(data.total / 30) - 1) * 30);
        return loadHistory(true);
      }
      summary.textContent = camera.selectedOptions[0].text + ' · ' + data.total + (data.total === 1 ? ' alert' : ' alerts');
      list.innerHTML = data.items.map(a =>
        `<article class="ca-row ca-alert-row"><time datetime="${escape(a.first_seen_at)}">${escape(localTime(a.first_seen_at))}</time>
        <div><h3>${escape(reasons[a.reason] || a.reason)}</h3><small>${escape(a.camera)} · ${escape(a.identity_name || 'Identity not verified')}</small></div>
        <span class="ca-badge ${escape(a.status)}">${escape(alertLabels[a.status] || a.status)}</span>
        <div class="ca-row-actions"><button data-alert="${escape(a.id)}">Review alert</button></div></article>`).join('') || '<p class="ca-empty">No alerts match these filters.</p>';
      el('ca-prev').disabled = offset === 0;
      el('ca-next').disabled = offset+30 >= data.total;
      el('ca-page-label').textContent = data.total ? 'Page ' + (offset/30+1) + ' of ' + Math.ceil(data.total/30) : '0 alerts';
    } catch (error) {
      if (request === historyRequest) summary.textContent = 'Could not refresh alert history. ' + error.message;
    }
  }
  el('ca-alert-list').onclick = event => {
    const id = event.target.closest('[data-alert]')?.dataset.alert;
    if (id) window.CameraAccessAlerts?.open(id);
  };
  el('ca-form').onsubmit = save;
  el('ca-form').oninput = event => { if (event.target.id !== 'ca-person-search') dirty = true; };
  el('ca-enabled').onchange = updateWarning;
  el('ca-alert-mode').onchange = () => { el('ca-pause-field').hidden = el('ca-alert-mode').value !== 'timed'; };
  const discard = () => !dirty || confirm('Discard unsaved changes to these permissions?');
  el('ca-close').onclick = () => { if (discard()) el('ca-editor').close(); };
  el('ca-editor').oncancel = event => { if (el('ca-save').disabled || !discard()) event.preventDefault(); };
  el('ca-reload').onclick = () => { if (discard()) openEditor(editor.pipeline_id); };
  let timer;
  el('ca-person-search').oninput = () => {
    clearTimeout(timer); peopleRequest++; peoplePage = 1;
    timer = setTimeout(searchPeople,200);
  };
  el('ca-people-prev').onclick = () => { peoplePage--; searchPeople(); };
  el('ca-people-next').onclick = () => { peoplePage++; searchPeople(); };
  el('ca-search').oninput = renderCameras;
  el('ca-filter').onchange = renderCameras;
  el('ca-refresh').onclick = () => { message(''); load(); if (alertsVisible()) loadHistory(); };
  el('ca-cameras-tab').onclick = () => { tabChosen = true; showTab(false); };
  el('ca-alerts-tab').onclick = () => { tabChosen = true; showTab(true); };
  for (const button of document.querySelectorAll('[data-shortcut]')) button.onclick = () => {
    tabChosen = true;
    const view = button.dataset.shortcut;
    if (view === 'alerts') { offset = 0; el('ca-history-camera').value = ''; el('ca-status').value = 'new'; showTab(true); el('ca-status').focus(); }
    else { showTab(false); resetFilters(view); el('ca-search').focus(); }
  };
  el('ca-history-camera').onchange = el('ca-status').onchange = () => { offset = 0; loadHistory(true); };
  el('ca-prev').onclick = () => { offset = Math.max(0,offset-30); loadHistory(true); };
  el('ca-next').onclick = () => { offset += 30; loadHistory(true); };
  el('ca-clear-person').onclick = () => { location.href = '/admin/camera-access' + (alertsVisible() ? '?tab=alerts' : ''); };
  window.addEventListener('camera-access-updated', () => { load(); if (alertsVisible()) loadHistory(); });
  window.addEventListener('beforeunload', event => {
    if (dirty && el('ca-editor').open) { event.preventDefault(); event.returnValue = ''; }
  });
  if (params.get('tab') === 'alerts') showTab(true);
  load();
})();
