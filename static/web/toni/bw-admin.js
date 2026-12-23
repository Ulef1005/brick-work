/* Admin lists and the existing import_progress observer. Writes use normal forms. */
(() => {
 function updateList(list) {
  const query = (list.querySelector('[data-bw-search]')?.value || '').toLowerCase();
  const filter = list.querySelector('[data-bw-filter]')?.value || 'all';
  const sort = list.querySelector('[data-bw-sort]')?.value || 'name';
  const container = list.querySelector('[data-bw-rows]');
  const rows = [...container.querySelectorAll('[data-bw-row]')].filter(row => !row.closest || row.closest('[data-bw-list]') === list);
  rows.sort((a,b) => sort === 'count' ? Number(b.dataset.count)-Number(a.dataset.count) : a.dataset.name.localeCompare(b.dataset.name));
  let visible = 0;
  for (const row of rows) {
   const used = Number(row.dataset.count)>0;
   row.hidden = !row.dataset.name.toLowerCase().includes(query) || (filter==='used'&&!used) || (filter==='unused'&&used) || (filter==='attention'&&!['failed','waiting_for_budget','to_check','unmatched'].includes(row.dataset.state)) || (filter==='done'&&row.dataset.state!=='done');
   if (!row.hidden) visible++;
   container.appendChild(row);
  }
  const count = list.querySelector('[data-bw-count]');
  if (count) count.textContent = `${visible} ${list.dataset?.noun || "values"}`;
  const chips = list.querySelector('[data-bw-chips]');
  if (chips) {
   chips.replaceChildren();
   for (const [selector, value, reset] of [['[data-bw-search]',query,''],['[data-bw-filter]',filter,'all']]) {
    if (!value || value === 'all') continue;
    const chip=document.createElement('button');chip.type='button';
    chip.textContent=`${value} · Remove`;chip.setAttribute('aria-label',`Remove filter: ${value}`);
    chip.addEventListener('click',()=>{list.querySelector(selector).value=reset;updateList(list);list.querySelector(selector).focus();});
    chips.appendChild(chip);
   }
  }
 }
 window.BrickAdminList = updateList;
 function reorder(value,index,offset) {
  const sources=value.split(',').map(s=>s.trim()).filter(Boolean);
  const target=index+offset;
  if (target>=0 && target<sources.length) [sources[index],sources[target]]=[sources[target],sources[index]];
  return sources.join(', ');
 }
 window.BrickAdminReorder = reorder;
 /* The note under an owner's name when another owner has it (#1798); it never blocks saving. */
 function sameOwner(value,known,me) {
  const plain=text=>String(text||'').trim().toLowerCase(),wanted=plain(value);
  const same=wanted&&known.find(row=>row.id!==me&&plain(row.name)===wanted);
  return same?`An owner called ${same.name} exists already. You can still save this one.`:'';
 }
 window.BrickAdminSameOwner = sameOwner;
 function ownerNotes() {
  const fields=[...document.querySelectorAll('[data-owner-name]')];
  const known=fields.filter(input=>input.dataset.ownerName).map(input=>({id:input.dataset.ownerName,name:input.defaultValue}));
  fields.forEach(input=>{
   const tell=()=>{document.getElementById(input.getAttribute('aria-describedby')).textContent=sameOwner(input.value,known,input.dataset.ownerName);};
   input.addEventListener('input',tell);tell();
  });
 }
 function priorityEditor(editor) {
  const input=editor.querySelector('[data-priority-input]');
  const list=editor.querySelector('[data-priority-list]');
  function render() {
   list.replaceChildren();
   const sources=input.value.split(',').map(s=>s.trim()).filter(Boolean);
   sources.forEach((source,index)=>{
    const row=document.createElement('li');
    const name=document.createElement('span');name.textContent=source;row.appendChild(name);
    for (const [label,offset] of [['Move up',-1],['Move down',1]]) {
     const button=document.createElement('button');button.type='button';button.textContent=label;
     button.setAttribute('aria-label',`${source}, ${label.toLowerCase()}`);
     button.disabled=index+offset<0||index+offset>=sources.length;
     button.addEventListener('click',()=>{input.value=reorder(input.value,index,offset);render();input.focus();});
     row.appendChild(button);
    }
    list.appendChild(row);
   });
  }
  input.addEventListener('input',render);render();
 }
 /* Key entry: Test and save stays off until every field holds a value; Clear and the pill follow the typing. */
 function keyState(values) {
  const filled = values.filter(v => String(v).trim() !== '');
  return {complete: values.length > 0 && filled.length === values.length, any: filled.length > 0};
 }
 window.BrickKeyState = keyState;
 function keyForm(form) {
  const inputs = [...form.querySelectorAll('[data-key-input]')];
  const submit = form.querySelector('[data-key-submit]');
  const clear = form.querySelector('[data-key-clear]');
  const pill = form.closest('[data-key-card]')?.querySelector('[data-key-pill]');
  const text = pill?.querySelector('[data-key-text]');
  const show = (tone, label) => { if (!pill) return; pill.className = 'bk-pill bk-' + tone; text.textContent = label; };
  function render() {
   const state = keyState(inputs.map(input => input.value));
   submit.disabled = !state.complete;
   if (clear) clear.hidden = !state.any;
   if (state.any) show('neutral', 'Not saved'); else show(pill?.dataset.keyTone || 'neutral', pill?.dataset.keyRest || 'Not set');
  }
  inputs.forEach(input => input.addEventListener('input', render));
  form.addEventListener('reset', () => setTimeout(render, 0));
  form.addEventListener('submit', () => setTimeout(() => { submit.disabled = true; submit.textContent = 'Testing...'; show('warning', 'Testing'); }, 0));
  render();
 }
 window.BrickKeyForm = keyForm;
 /* #1788: a source switch saves at the tap. It sends the position it shows, never "toggle", so a repeat changes nothing more. */
 function sourceSwitch(form) {
  const find = name => form.querySelector(`[data-source-${name}]`);
  const box = form.querySelector('input[name="enabled"]');
  const word = find('word'), failure = find('failure'), line = find('error'), retry = find('retry');
  let confirmed = box.checked, sending = false, wordTimer;
  const post = enabled => {
   const data = new FormData();
   for (const [name, value] of [['action', 'source'], ['source', form.querySelector('input[name="source"]').value], ['enabled', enabled ? 'yes' : 'no'], ['reply', 'json']]) data.append(name, value);
   return window.BrickRequest.send(window.location.pathname, data, {csrf: form.querySelector('input[name="csrf_token"]').value, task: 'repeat'});
  };
  const show = error => {
   const refused = Boolean(error) && ['said', 'refused'].includes(error.kind);
   if (refused) box.checked = confirmed;
   if ((!error || refused) && document.activeElement === retry) box.focus();   // Retry goes: the focus stays in the row
   line.textContent = error ? window.BrickRequest.say(error, 'repeat') : '';
   retry.hidden = !error || refused;
   failure.hidden = !error;
   word.textContent = error ? '' : 'Saved';
   if (!error) wordTimer = setTimeout(() => { word.textContent = ''; }, 4000);
  };
  const save = async () => {
   if (sending) return;   // the running save looks at the switch again when its answer arrives
   sending = true;
   clearTimeout(wordTimer); word.textContent = '';
   let position, failed;
   do {
    position = box.checked; failed = null;
    const slow = setTimeout(() => { word.textContent = 'Saving…'; }, 1000);
    try { await post(position); confirmed = position; } catch (error) { failed = error; }
    clearTimeout(slow);
   } while (box.checked !== position);
   sending = false;
   show(failed);
  };
  box.addEventListener('change', save);
  retry.addEventListener('click', save);
  form.addEventListener('submit', event => { event.preventDefault(); save(); });
 }
 window.BrickSourceSwitch = sourceSwitch;
 document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('[data-key-form]').forEach(keyForm);
  document.querySelectorAll('[data-source-switch]').forEach(sourceSwitch);
  document.querySelectorAll('img[data-bw-fallback]').forEach(img => {
   const replace = () => { const tile = document.createElement('span'); tile.className = 'bw-no-image bw-booklet-pic'; tile.textContent = 'No image'; img.replaceWith(tile); };
   if (img.complete && img.naturalWidth === 0 && img.src) replace(); else img.addEventListener('error', replace, {once: true});
  });
  document.querySelectorAll('[data-priority-editor]').forEach(priorityEditor);
  ownerNotes();
  document.querySelectorAll('[data-bw-list]').forEach(list => {
   // A source switch is no list tool: sorting the rows again would take the focus from it (#1788).
   list.querySelectorAll('input,select').forEach(input => { if (!input.closest?.('[data-source-switch]')) input.addEventListener('input',()=>updateList(list)); });
   updateList(list);
  });
  const config = document.querySelector('[data-bw-jobs]');
  if (!config || !window.BrickImportProgress) return;
  // The panels show the server's snapshot of each job; the page itself is the one live source (#218).
  const channel = {connected:navigator.onLine, on(){}, off(){}};
  const mount = scope => [...scope.querySelectorAll('[data-import-job]')].map(el => {
   const panel = new window.BrickImportProgress(el,channel,{
   jobId:Number(el.dataset.importJob),
   retry(job,step) {
    const form = document.createElement('form'); form.method='post';
    for (const [name,value] of Object.entries({job,step,csrf_token:config.dataset.csrf})) {
     const field = document.createElement('input'); field.type='hidden';field.name=name;field.value=value;form.appendChild(field);
    }
    document.body.appendChild(form);form.submit();return true;
   }
  });
   const steps=JSON.parse(el.dataset.importSnapshot||'[]');
   const completed=steps.filter(s=>s.state==='done').length;
   // The active step goes last, so the bar and the message show it rather than the last queued step (#218).
   const active=steps.find(s=>s.state!=='done');
   for (const step of active?[...steps.filter(s=>s!==active),active]:steps) {
    const state=step.state==='waiting_for_budget'?'waiting':step.state==='queued'||step.state==='running'?'started':step.state;
    panel.update({job_id:Number(el.dataset.importJob),step:step.name,source:step.source,state,
     count:step.count,total:step.total,total_steps:steps.length,completed_steps:completed,
     job_state:el.dataset.importState,error:step.error,retry:state==='failed',
     message:step.error||(el.dataset.pictureRefresh==='true'?`Downloading images · ${step.count} of ${step.total} · ${step.state.replaceAll('_',' ')}`:`${step.name.replaceAll('_',' ')} · ${step.state.replaceAll('_',' ')}`)});
   }
   if (el.dataset.importState==='done') panel.update({job_id:Number(el.dataset.importJob),step:null,state:'done',
    total_steps:steps.length,completed_steps:completed,count:1,total:1,job_state:'done',message:el.dataset.pictureRefresh==='true'?`Downloading images · ${steps[0].count} of ${steps[0].total} · complete`:'Import complete'});
   return panel;
  });
  const live = document.querySelector('[data-jobs-live]');
  let panels = mount(live || document);
  const OPEN = new Set(['queued','running','waiting_for_budget']);
  const SLOTS = ['[data-jobs-batches]', '[data-jobs-shown-slot]', '[data-bw-rows]'];
  const FAST = 5000, SLOW = 60000;
  let busy = false, delay = FAST, timer = null;
  const open = () => [...live.querySelectorAll('[data-state]')].some(n => OPEN.has(n.dataset.state));
  // #218: fetch the Jobs page again and swap in its job area: batches, state lines, step counts and new jobs update without a reload.
  // Every 5 s while something changes; when a fetch changes nothing (a job waiting hours for budget, an interrupted job, a queue
  // with no worker) the wait doubles up to a minute, and a settled page looks once a minute for jobs started elsewhere. The search and
  // filters stay, an open "failed · why" list stays open, and nothing is swapped while focus is inside the job area.
  const refresh = async () => {
   if (!live || busy || document.visibilityState === 'hidden' || !navigator.onLine) return false;
   const focus = document.activeElement;
   if (focus && SLOTS.some(slot => live.querySelector(slot)?.contains?.(focus))) return false;
   busy = true;
   try {
    const html = await window.BrickRequest.read(window.location.href, {as:'text', cache:'no-store', task:'read'});
    const fresh = new DOMParser().parseFromString(html, 'text/html').querySelector('[data-jobs-live]');
    if (!fresh) return false;
    if (SLOTS.every(slot => live.querySelector(slot)?.innerHTML === fresh.querySelector(slot)?.innerHTML)) return false;
    const opened = new Set([...live.querySelectorAll('details[open]')].map(d => d.closest('[id]')?.id).filter(Boolean));
    panels.forEach(p => p.destroy());
    for (const slot of SLOTS) {
     const now = live.querySelector(slot), next = fresh.querySelector(slot);
     if (now && next) now.replaceChildren(...next.childNodes);
    }
    opened.forEach(id => live.querySelector(`#${CSS.escape(id)} details`)?.setAttribute('open', ''));
    live.querySelectorAll('[data-bw-list]').forEach(updateList);
    panels = mount(live);
    return true;
   } catch { return false; /* The last rendered state stays until the next try. */ }
   finally { busy = false; }
  };
  const schedule = wait => { clearTimeout(timer); timer = setTimeout(tick, wait); };
  const tick = async () => {
   const changed = await refresh();
   delay = changed ? FAST : Math.min(SLOW, delay * 2);
   schedule(live && open() ? delay : SLOW);
  };
  const wake = () => { if (document.visibilityState !== 'hidden') { delay = FAST; schedule(FAST); } };
  if (live) schedule(open() ? FAST : SLOW);
  window.BrickAdminJobsRefresh = refresh;
  document.addEventListener('visibilitychange', wake);
  window.addEventListener('pageshow', event => { if (event.persisted) wake(); });
  window.addEventListener('pagehide', () => { clearTimeout(timer); });
 });
})();

// A long synchronous form (catalogue load): show a busy state until the page reloads.
(typeof document.querySelectorAll === 'function' ? document.querySelectorAll('form[data-busy-form]') : []).forEach((form) => form.addEventListener('submit', (event) => {
  if (form.getAttribute('aria-busy') === 'true') { event.preventDefault(); return; }
  form.setAttribute('aria-busy', 'true');
  const button = form.querySelector('button[data-busy-label]');
  if (button) {
    button.textContent = button.dataset.busyLabel;
    // Disable after the submit has been collected, so the form still posts.
    setTimeout(() => { button.disabled = true; }, 0);
  }
  const note = form.querySelector('[data-busy-note]');
  if (note) note.hidden = false;
}));

/* #460 · Settings rows: the row the URL hash names is open (also when the hash names something inside a row), and a save
   tells the server which row it came from so that row is open again afterwards. `name` on the rows makes them exclusive. */
(() => {
 const rows = [...(document.querySelectorAll?.('details.bw-set') || [])];
 if (!rows.length) return;
 const openForHash = () => {
  const id = decodeURIComponent(location.hash.slice(1));
  const target = id && document.getElementById(id);
  if (!target) return;
  const row = target.closest('details.bw-set');
  if (row) {
   // Without exclusive-accordion support the other rows are closed by hand.
   rows.forEach(other => { if (other !== row) other.open = false; });
   row.open = true;
  }
  // The section anchors (#set-sources) name a collapsed group, or a section holding rows: open the group itself and every one around it.
  if (target.tagName === 'DETAILS') target.open = true;
  for (let node = target.parentElement?.closest('details'); node; node = node.parentElement?.closest('details')) node.open = true;
  target.scrollIntoView?.({block: 'start'});
 };
 openForHash();
 window.addEventListener('hashchange', openForHash);
 for (const row of rows) row.addEventListener('toggle', () => {
  if (row.open) rows.forEach(other => { if (other !== row) other.open = false; });
 });
 const form = document.querySelector('[data-settings-form]');
 form?.addEventListener('submit', event => {
  const from = (event.submitter || document.activeElement)?.closest?.('details.bw-set');
  const field = form.querySelector('[data-settings-row]');
  if (from?.id && field) field.value = from.id;
 });
})();
