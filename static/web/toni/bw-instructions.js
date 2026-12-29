/* Candidates are inert until a confirmed tick list is posted. */
(() => {
 'use strict';
 const LIMIT=20*1024*1024;
 const names={rebrickable:'Rebrickable',peeron:'Peeron',official:'Official'};
 let officialLimit=500*1024*1024;
 const fileLimit=c=>c.source==='official'?officialLimit:LIMIT;
 const available=c=>!c.file_id&&(c.size==null||c.size<=fileLimit(c));
 const profiles={AT:['Europe','English'],DE:['Europe','German'],GB:['Europe','English'],UK:['Europe','English'],FR:['Europe','French'],US:['North America','English'],CA:['North America','English'],AU:['Oceania','English']};
 const languages={en:'english',de:'german',fr:'french'};
 const locales={AT:'en-gb',DE:'de-de',GB:'en-gb',UK:'en-gb',FR:'fr-fr',US:'en-us',CA:'en-ca',AU:'en-au'};
 const matches=(c,region)=>{if(c.source==='official')return c.region===(locales[region]||'en-us');const [area,language]=profiles[region]||[region,null],spoken=(c.language||'').toLowerCase();return (!c.region||[region.toLowerCase(),area.toLowerCase(),'any','worldwide',...(['UK','GB'].includes(region)?['uk','gb']:[])].includes(c.region.toLowerCase()))&&(!language||!spoken||(languages[spoken]||spoken)===language.toLowerCase());};
 const defaults=(files,region)=>{let used=0;return files.filter(c=>{if(!available(c)||c.size==null||used+c.size>officialLimit||!(c.source==='peeron'?files.length===1:matches(c,region)))return false;used+=c.size;return true;}).map(c=>c.id);};
 const total=files=>({count:files.length,bytes:files.reduce((n,c)=>n+(c.size||0),0),unknown:files.some(c=>c.size==null)});
 const mb=n=>`${(n/1024/1024).toFixed(n?1:0)} MB`;
 class Selection {
  constructor(region){this.region=region;this.touched=new Map();this.checked=new Set();this.groups=[];}
  update(groups){this.groups=groups;this.retick();}
  retick(region=this.region){this.region=region;this.checked=new Set();let used=0;for(const g of this.groups){const preset=new Set(defaults(g.candidates,region));for(const c of g.candidates)if(available(c)&&(this.touched.has(c.id)?this.touched.get(c.id):preset.has(c.id)&&used+(c.size||0)<=officialLimit)){this.checked.add(c.id);used+=c.size||0;}}}
  touch(id,checked){this.touched.set(id,checked);this.retick();}
  files(){return this.groups.flatMap(g=>g.candidates).filter(c=>this.checked.has(c.id));}
 }
 window.BrickInstructions={defaults,total,Selection,available,matches};
 const root=document.querySelector('#bw-instructions');if(!root)return;
 officialLimit=Number(root.dataset.officialLimit)||officialLimit;
 const $=name=>root.querySelector(`[data-if-${name}]`);
 const editable=root.dataset.edit==='yes';
 let region=root.dataset.region;
 try{region=localStorage.getItem('bw-instruction-region')||region;}catch{}
 const selection=new Selection(region);
 const regionInput=$('region');
 if(!Array.from(regionInput.options).some(o=>o.value===region)){const option=document.createElement('option');option.value=region;option.textContent=region;regionInput.append(option);}
 regionInput.value=region;
 const el=(tag,text,cls)=>window.BrickRequest.el(tag,text,cls);
 let jobs=root.dataset.jobs?root.dataset.jobs.split(',').map(Number):[],download=null,timer=null,queueMessage='';
 const say=text=>{$('message').textContent=text;};
 const failed=error=>say(window.BrickRequest.say(error,'once'));
 const api=data=>window.BrickRequest.send(root.dataset.url,data,{csrf:root.dataset.csrf,task:'once'});
 const saveURL=()=>{const u=new URL(location.href);u.searchParams.delete('item');if(jobs.length)u.searchParams.set('jobs',jobs.join(','));if(download)u.searchParams.set('download',download);else u.searchParams.delete('download');history.replaceState(null,'',u);};
 const render=()=>{
  const query=$('search').value.toLowerCase(),filter=$('filter').value,sort=$('sort').value;
  $('groups').replaceChildren();$('summary').replaceChildren();
  let groups=[...selection.groups];if(sort==='name')groups.sort((a,b)=>a.name.localeCompare(b.name));
  for(const g of groups){
   const group=el('section',null,'if-group'),identity=el('header',null,'if-identity');identity.append(el('span',g.born_key||'Unidentified set','mono'),el('strong',g.name));group.append(identity);
   let visible=0;
   for(const c of g.candidates){
    if(!`${g.born_key} ${g.name} ${c.title} ${names[c.source]}`.toLowerCase().includes(query)||filter&&(filter==='available'?!available(c):c.source!==filter))continue;
    visible++;
    const row=el('div',null,'if-file'),label=el('label',null,'if-control');
    if(editable){const tick=el('input');tick.type='checkbox';tick.value=c.id;tick.checked=selection.checked.has(c.id);tick.disabled=!available(c);tick.addEventListener('change',()=>{selection.touch(c.id,tick.checked);render();});label.append(tick);}
    label.append(el('strong',c.booklets>1?`Booklet ${c.booklet} of ${c.booklets}`:c.title));
    const meta=el('div',null,'if-meta');meta.append(el('span',names[c.source]||c.source,'if-source'),el('span',`${c.language||'Any language'}${c.region?' · '+c.region:''}`),el('span',c.size==null?'Size unknown':mb(c.size),'mono'));
    row.append(label,meta);
    if(!available(c))row.append(el('p',c.file_id?'Already have this file':`Over ${mb(fileLimit(c))}`,'if-muted'));
    group.append(row);
   }
   if(g.error)group.append(el('p',g.error,'notice'));
   if(g.error&&g.sources_tried.length&&editable){const retry=el('button','Retry sources');retry.type='button';retry.addEventListener('click',()=>find({item_ids:[g.item_id]}));group.append(retry);}
   if(!g.candidates.length){group.append(el('strong',g.state==='queued'||g.state==='running'?'Looking for PDFs':'No PDF found'));if(g.sources_tried.length)group.append(el('p','Looked in '+g.sources_tried.map(s=>names[s]||s).join(', ')+'.'));}
   if(visible||!g.candidates.length||g.error)$('groups').append(group);
   const ticked=g.candidates.filter(c=>selection.checked.has(c.id));const sum=total(ticked);
   $('summary').append(el('p',`${g.name} · ${sum.count} · ${mb(sum.bytes)}${sum.unknown?' + unknown':''}`));
  }
  const sum=total(selection.files());$('total').textContent=`${sum.count} files ticked · ${mb(sum.bytes)}${sum.unknown?' + unknown sizes':''}`;
  $('count').textContent=`${selection.groups.length} sets · ${selection.groups.flatMap(g=>g.candidates).length} files found`;
  if(editable){$('download').textContent=`Download ${sum.count} files`;$('download').disabled=!sum.count;$('hint').textContent=sum.count?'Nothing is downloaded before you choose Download.':'Tick at least one file.';}
 };
 const poll=async()=>{
  clearTimeout(timer);
  try{
   const query=new URLSearchParams({jobs:jobs.join(',')});if(download)query.set('download',download);
   const data=await window.BrickRequest.read(root.dataset.url+'/status?'+query,{task:'read'});
   selection.update(data.groups);render();
   const searching=data.groups.some(g=>['queued','running','waiting_for_budget'].includes(g.state));
   if(!download)say(queueMessage||(searching?`Looked up ${data.groups.filter(g=>g.state==='done').length} of ${jobs.length} sets`:''));
   let running=false;
   if(data.download){const job=data.download;running=['queued','running','waiting_for_budget'].includes(job.state);const done=job.steps.filter(s=>s.state==='done').length,failed=job.steps.filter(s=>s.state==='failed').length;
    $('heading').textContent=job.state==='done'?`${done} files added`:failed?`${done} files added · ${failed} failed`:job.state==='waiting_for_budget'?'Waiting for the source':`Downloading · ${done} of ${job.steps.length} files`;
    $('bar').max=job.steps.length;$('bar').value=done;$('files').replaceChildren();
    for(const step of job.steps){const c=selection.groups.flatMap(g=>g.candidates).find(c=>c.id===Number(step.name));const row=el('div',null,'if-file');row.append(el('strong',c?c.title:`File ${step.name}`),el('span',`${step.state==='done'?'Finished':step.state==='queued'?'Not started':step.state.replaceAll('_',' ')}${step.error?' · '+step.error:''}`));$('files').append(row);}
    if(editable){$('retry').hidden=!failed||job.owner_alive;const remaining=job.steps.filter(s=>['queued','waiting_for_budget'].includes(s.state)).length;$('cancel').hidden=!remaining;$('cancel').textContent=`Cancel ${remaining} not started`;}
   }
   if(searching||running)timer=setTimeout(poll,1000);
  }catch{say('No network · progress could not be loaded. Your job is kept.');const retry=el('button','Retry connection');retry.type='button';retry.addEventListener('click',()=>{retry.remove();poll();});$('message').append(retry);}
 };
 const results=()=>{if($('choose'))$('choose').hidden=true;$('results').hidden=false;};
 const find=async(options)=>{
  say('Looking for PDFs');
  try{const result=await api({action:'find',region:selection.region,...options});jobs=result.jobs;queueMessage=result.message||'';download=null;selection.touched.clear();results();saveURL();if(!jobs.length){selection.update([]);render();say(result.message);return;}await poll();}
  catch(error){failed(error);}
 };
 regionInput.addEventListener('change',()=>{selection.retick(regionInput.value);try{localStorage.setItem('bw-instruction-region',regionInput.value);}catch{}render();});
 for(const name of ['search','filter','sort'])$(name).addEventListener(name==='search'?'input':'change',render);
 if(editable){
  $('choose').addEventListener('submit',e=>{e.preventDefault();find({mode:$('choose').elements.mode.value,numbers:$('choose').elements.numbers.value});});
  $('all').addEventListener('click',()=>{for(const g of selection.groups)for(const c of g.candidates)if(available(c))selection.touched.set(c.id,true);selection.retick();render();});
  $('clear').addEventListener('click',()=>{for(const g of selection.groups)for(const c of g.candidates)selection.touched.set(c.id,false);selection.retick();render();});
  $('change').addEventListener('click',()=>{$('choose').hidden=false;$('results').hidden=true;clearTimeout(timer);});
  $('download').addEventListener('click',async()=>{const ids=[...selection.checked];if(!ids.length)return;$('download').disabled=true;try{const result=await api({action:'download',candidate_ids:ids});download=result.download;saveURL();$('results').hidden=true;$('progress').hidden=false;await poll();}catch(error){failed(error);render();}});
  $('cancel').addEventListener('click',async()=>{try{await api({action:'cancel',job_ids:[download]});await poll();}catch(error){failed(error);}});
  $('retry').addEventListener('click',async()=>{try{await window.BrickRequest.send(`/manage/add/jobs/${download}/retry`,{},{csrf:root.dataset.csrf,task:'once'});$('retry').hidden=true;await poll();}catch(error){failed(error);}});
 }
 // Move the region control in the DOM: phone header, desktop summary.
 const regionLabel=regionInput.parentElement,slot=el('div');root.querySelector('.if-steps').after(slot);
 const moveRegion=()=>{(matchMedia(window.BrickWidths.instructionsPhone).matches?slot:root.querySelector('.if-summary')).prepend(regionLabel);};moveRegion();window.addEventListener('resize',moveRegion);
 const initialDownload=new URL(location.href).searchParams.get('download');if(initialDownload&&/^\d+$/.test(initialDownload)){download=Number(initialDownload);$('progress').hidden=false;}
 if(jobs.length){results();if(download)$('results').hidden=true;poll();}else if(editable&&/^\d+$/.test(root.dataset.item)){find({item_ids:[Number(root.dataset.item)]});}
})();

(() => {
 'use strict';
 if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return;
 const root = document.querySelector('[data-bw-folder-root]');
 if (!root || !root.dataset || !root.dataset.stateUrl) return;
 const slot = root.querySelector('[data-bw-folder-slot]');
 const note = root.querySelector('[data-bw-folder-note]');
 const noteText = root.querySelector('[data-bw-folder-note-text]');
 const undoBtn = root.querySelector('[data-bw-folder-undo]');
 const dialog = root.querySelector('[data-bw-folder-dialog]');
 const sheetSub = root.querySelector('[data-bw-folder-sheet-sub]');
 const sheetClose = root.querySelector('[data-bw-folder-sheet-close]');
 const searchInput = root.querySelector('[data-bw-folder-search]');
 const searchMsg = root.querySelector('[data-bw-folder-search-msg]');
 const picks = root.querySelector('[data-bw-folder-picks]');
 const assignBtn = root.querySelector('[data-bw-folder-assign]');
 const csrf = root.dataset.csrf || '';
 const stateUrl = root.dataset.stateUrl;
 const filesUrl = root.dataset.filesUrl;
 const searchUrl = root.dataset.searchUrl;
 const undoUrl = root.dataset.undoUrl;
 let pollTimer = null;
 let lastEventId = null;
 let activeAssignUrl = null;
 let activeTrigger = null;
 let searchTimer = null;

 const showNote = (message, eventId = null) => {
  if (!note || !noteText) return;
  noteText.textContent = message || '';
  lastEventId = eventId == null ? null : eventId;
  if (undoBtn) undoBtn.hidden = lastEventId == null;
  note.hidden = false;
  if (typeof note.focus === 'function') note.focus();
 };

 const stopPolling = () => {
  if (pollTimer != null) {
   clearTimeout(pollTimer);
   pollTimer = null;
  }
 };

 const currentSection = () => slot ? slot.querySelector('[data-bw-folder-section]') : null;

 const updateProgress = (count) => {
  const sec = currentSection();
  const text = sec && sec.querySelector('[data-bw-folder-progress-text]');
  if (!text) return;
  text.textContent = count > 0
   ? `Scanning the instruction folder · ${Number(count).toLocaleString()} PDFs so far`
   : 'Scanning the instruction folder';
 };

 const schedulePoll = () => {
  stopPolling();
  const sec = currentSection();
  if (!sec || sec.dataset.bwFolderStatus !== 'scanning' || document.hidden) return;
  pollTimer = setTimeout(pollOnce, 2000);
 };

 const applyState = (data) => {
  if (!data) return;
  if (data.status === 'scanning') {
   updateProgress(data.found || 0);
   const sec = currentSection();
   if (sec) sec.dataset.bwFolderStatus = 'scanning';
   schedulePoll();
   return;
  }
  stopPolling();
  if (typeof data.html === 'string' && slot) slot.innerHTML = data.html;
 };

 const refreshState = async () => {
  const res = await fetch(stateUrl, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
  const data = await res.json();
  applyState(data);
  return data;
 };

 const pollOnce = async () => {
  pollTimer = null;
  if (document.hidden) return;
  try {
   await refreshState();
  } catch {
   schedulePoll();
  }
 };

 const appendHtmlRows = (list, html, oldMore) => {
  const tpl = document.createElement('template');
  tpl.innerHTML = html;
  const rows = Array.from(tpl.content.querySelectorAll('.bw-folder-file'));
  for (const row of rows) list.appendChild(row);
  const newMore = tpl.content.querySelector('[data-bw-folder-more]');
  if (oldMore) oldMore.remove();
  if (newMore && list.parentElement) list.after(newMore);
 };

 const loadMore = async (moreWrap) => {
  const which = moreWrap.dataset.which;
  const offset = moreWrap.dataset.offset || '0';
  const btn = moreWrap.querySelector('[data-bw-folder-more-btn]');
  if (btn) btn.disabled = true;
  try {
   const url = `${filesUrl}?which=${encodeURIComponent(which)}&offset=${encodeURIComponent(offset)}&limit=30`;
   const res = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'text/html' } });
   if (!res.ok) throw new Error('Request failed');
   const html = await res.text();
   const sec = currentSection();
   const list = sec && sec.querySelector(`[data-bw-folder-list="${which}"]`);
   if (list) appendHtmlRows(list, html, moreWrap);
  } catch {
   if (btn) btn.disabled = false;
   showNote('Could not load more files. Try again.');
  }
 };

 const loadFold = async (fold) => {
  if (fold.dataset.loaded === '1') return;
  fold.dataset.loaded = '1';
  const which = fold.dataset.bwFolderFold;
  const list = fold.querySelector(`[data-bw-folder-list="${which}"]`);
  if (!list) return;
  try {
   const url = `${filesUrl}?which=${encodeURIComponent(which)}&offset=0&limit=30`;
   const res = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'text/html' } });
   if (!res.ok) throw new Error('Request failed');
   appendHtmlRows(list, await res.text(), null);
  } catch {
   fold.dataset.loaded = '';
   showNote('Could not load files. Try again.');
  }
 };

 const postForm = async (url, formData) => {
  const res = await fetch(url, {
   method: 'POST',
   body: formData,
   credentials: 'same-origin',
   headers: { Accept: 'application/json' },
  });
  let data = {};
  try { data = await res.json(); } catch {}
  return { ok: res.ok, data };
 };

 const focusables = () => dialog
  ? Array.from(dialog.querySelectorAll('button,input,select,textarea,a[href],[tabindex]:not([tabindex="-1"])'))
   .filter((el) => !el.disabled && el.offsetParent !== null)
  : [];

 const closeDialog = () => {
  if (!dialog) return;
  clearTimeout(searchTimer);
  if (typeof dialog.close === 'function' && dialog.open) dialog.close();
  else dialog.removeAttribute('open');
  activeAssignUrl = null;
  if (activeTrigger && typeof activeTrigger.focus === 'function') activeTrigger.focus();
  activeTrigger = null;
 };

 const openDialog = (trigger) => {
  if (!dialog) return;
  activeTrigger = trigger;
  activeAssignUrl = trigger.dataset.assignUrl || null;
  const name = trigger.dataset.fileName || '';
  const folder = trigger.dataset.fileFolder || '';
  if (sheetSub) sheetSub.textContent = folder ? `${name} · ${folder}` : name;
  if (searchInput) searchInput.value = '';
  if (searchMsg) { searchMsg.textContent = ''; searchMsg.hidden = true; }
  if (picks) { picks.replaceChildren(); picks.hidden = true; }
  if (assignBtn) assignBtn.disabled = true;
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else dialog.setAttribute('open', '');
  if (searchInput && typeof searchInput.focus === 'function') searchInput.focus();
 };

 const renderPicks = (items) => {
  if (!picks || !searchMsg) return;
  picks.replaceChildren();
  const sets = (items || []).filter((item) => !item.custom && item.number_source !== 'custom' && item.source !== 'custom');
  if (!sets.length) {
   picks.hidden = true;
   searchMsg.textContent = 'No matching sets.';
   searchMsg.hidden = false;
   if (assignBtn) assignBtn.disabled = true;
   return;
  }
  searchMsg.hidden = true;
  for (const item of sets) {
   const label = document.createElement('label');
   label.className = 'bw-folder-pick';
   const radio = document.createElement('input');
   radio.type = 'radio';
   radio.name = 'bw_folder_pick';
   radio.value = item.number || item.item_no || '';
   const img = item.image
    ? Object.assign(document.createElement('img'), { src: item.image, alt: '' })
    : Object.assign(document.createElement('span'), { className: 'bw-folder-pick-ph' });
   const text = document.createElement('span');
   const mono = document.createElement('span');
   mono.className = 'bw-folder-mono';
   mono.textContent = radio.value;
   const title = document.createElement('b');
   title.textContent = item.name || radio.value;
   const meta = document.createElement('small');
   meta.textContent = [item.theme, item.year].filter(Boolean).join(' · ');
   text.append(mono, title, meta);
   label.append(radio, img, text);
   picks.appendChild(label);
  }
  picks.hidden = false;
  if (assignBtn) assignBtn.disabled = true;
 };

 const runSearch = async () => {
  if (!searchInput || !searchMsg || !picks) return;
  const q = searchInput.value.trim();
  if (!q) {
   picks.replaceChildren();
   picks.hidden = true;
   searchMsg.hidden = true;
   if (assignBtn) assignBtn.disabled = true;
   return;
  }
  try {
   const url = `${searchUrl}?type=set&q=${encodeURIComponent(q)}`;
   const res = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
   const data = await res.json();
   if (!res.ok) {
    picks.replaceChildren();
    picks.hidden = true;
    searchMsg.textContent = data.error || 'Catalogue is not available';
    searchMsg.hidden = false;
    return;
   }
   renderPicks(data.items || []);
  } catch {
   picks.replaceChildren();
   picks.hidden = true;
   searchMsg.textContent = 'Catalogue is not available';
   searchMsg.hidden = false;
  }
 };

 root.addEventListener('click', (event) => {
  const moreBtn = event.target.closest('[data-bw-folder-more-btn]');
  if (moreBtn) {
   const wrap = moreBtn.closest('[data-bw-folder-more]');
   if (wrap) loadMore(wrap);
   return;
  }
  const chooseBtn = event.target.closest('[data-bw-folder-choose]');
  if (chooseBtn) openDialog(chooseBtn);
 });

 root.addEventListener('toggle', (event) => {
  const fold = event.target;
  if (fold && fold.matches && fold.matches('[data-bw-folder-fold]') && fold.open) loadFold(fold);
 }, true);

 root.addEventListener('submit', async (event) => {
  const form = event.target;
  if (form.matches('[data-bw-folder-scan-form]')) {
   event.preventDefault();
   const btn = form.querySelector('button[type="submit"]');
   if (btn) btn.disabled = true;
   const { ok, data } = await postForm(form.action, new FormData(form));
   if (!ok) {
    if (btn) btn.disabled = false;
    showNote(data.message || 'Nothing was saved · review the values and try again');
    return;
   }
   try { await refreshState(); } catch { schedulePoll(); }
   return;
  }
  if (form.matches('[data-bw-folder-form]')) {
   event.preventDefault();
   const btn = form.querySelector('button[type="submit"]');
   if (btn) btn.disabled = true;
   const { ok, data } = await postForm(form.action, new FormData(form));
   if (!ok) {
    if (btn) btn.disabled = false;
    showNote(data.message || 'Nothing was saved · review the values and try again');
    return;
   }
   try { await refreshState(); } catch {}
   showNote(data.message || 'Saved', data.event_id);
  }
 });

 if (undoBtn) {
  undoBtn.addEventListener('click', async () => {
   if (lastEventId == null) return;
   undoBtn.disabled = true;
   try {
    const res = await fetch(undoUrl, {
     method: 'POST',
     credentials: 'same-origin',
     headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
     body: JSON.stringify({ event_id: lastEventId, csrf_token: csrf }),
    });
    const data = await res.json();
    if (!res.ok) {
     showNote(data.message || 'Nothing was undone');
     return;
    }
    try { await refreshState(); } catch {}
    showNote(data.message || 'Undone', null);
   } catch {
    showNote('Nothing was undone');
   } finally {
    undoBtn.disabled = false;
   }
  });
 }

 if (dialog) {
  if (sheetClose) sheetClose.addEventListener('click', closeDialog);
  dialog.addEventListener('cancel', (event) => {
   event.preventDefault();
   closeDialog();
  });
  dialog.addEventListener('keydown', (event) => {
   if (event.key === 'Escape') {
    event.preventDefault();
    closeDialog();
    return;
   }
   if (event.key === 'Tab') {
    const items = focusables();
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) {
     event.preventDefault();
     last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
     event.preventDefault();
     first.focus();
    }
   }
  });
  dialog.addEventListener('click', (event) => {
   if (event.target === dialog) closeDialog();
  });
 }

 if (searchInput) {
  searchInput.addEventListener('input', () => {
   clearTimeout(searchTimer);
   searchTimer = setTimeout(runSearch, 200);
  });
 }

 if (picks) {
  picks.addEventListener('change', (event) => {
   if (assignBtn && event.target && event.target.name === 'bw_folder_pick') {
    assignBtn.disabled = !event.target.value;
   }
  });
 }

 if (assignBtn) {
  assignBtn.addEventListener('click', async () => {
   if (!activeAssignUrl || !picks) return;
   const chosen = picks.querySelector('input[name="bw_folder_pick"]:checked');
   if (!chosen || !chosen.value) return;
   assignBtn.disabled = true;
   const fd = new FormData();
   fd.append('csrf_token', csrf);
   fd.append('number', chosen.value);
   const { ok, data } = await postForm(activeAssignUrl, fd);
   if (!ok) {
    if (searchMsg) {
     searchMsg.textContent = data.message || 'Nothing was saved · review the values and try again';
     searchMsg.hidden = false;
    }
    assignBtn.disabled = false;
    return;
   }
   closeDialog();
   try { await refreshState(); } catch {}
   showNote(data.message || 'Linked to the set', data.event_id);
  });
 }

 document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopPolling();
  else schedulePoll();
 });

 schedulePoll();
})();
