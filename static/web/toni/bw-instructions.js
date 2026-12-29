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

// The Instruction folder section of the Instruction files page (#1995).
(() => {
 'use strict';
 if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return;
 const root = document.querySelector('[data-bw-folder-root]');
 if (!root || !root.dataset || !root.dataset.stateUrl) return;
 const part = (name) => root.querySelector(`[data-bw-folder-${name}]`);
 const slot = part('slot'), note = part('note'), noteText = part('note-text'), undoBtn = part('undo');
 const dialog = part('dialog'), sheetSub = part('sheet-sub'), sheetClose = part('sheet-close');
 const searchInput = part('search'), searchMsg = part('search-msg'), picks = part('picks'), assignBtn = part('assign');
 const { csrf, stateUrl, filesUrl, searchUrl, undoUrl } = root.dataset;
 const Request = window.BrickRequest;
 const KEPT = 'bw-folder-note', FAILED_POLLS = 5;
 let pollTimer = null, failedPolls = 0, lastEventId = null, reloadDue = false;
 let activeAssignUrl = null, activeTrigger = null, searchTimer = null, searchTurn = 0;
 let unread = false;      // a scan was accepted and its state has not been read yet

 const showNote = (message, eventId = null) => {
  noteText.textContent = message || '';
  lastEventId = eventId;
  undoBtn.hidden = eventId == null;
  note.hidden = false;
  note.focus();
 };
 const failed = (error, task) => showNote(Request.say(error, task));

 // A change also moves the Booklets list and the headline: the page is read again, and the note waits in the tab's storage.
 const reloadWith = (kept) => {
  try { sessionStorage.setItem(KEPT, JSON.stringify(kept)); } catch {}
  location.reload();
 };
 const showKept = () => {
  let kept = null;
  try { kept = JSON.parse(sessionStorage.getItem(KEPT)); sessionStorage.removeItem(KEPT); } catch {}
  if (!kept) return;
  if (kept.message) showNote(kept.message, kept.event == null ? null : kept.event);
  else focusHeading();
 };

 const section = () => slot.querySelector('[data-bw-folder-section]');
 const scanning = () => { const now = section(); return Boolean(now) && now.dataset.bwFolderStatus === 'scanning'; };
 const focusHeading = () => { const heading = slot.querySelector('h2'); if (heading) heading.focus({ preventScroll: true }); };

 const stopPolling = () => { clearTimeout(pollTimer); pollTimer = null; };
 const schedulePoll = () => {
  stopPolling();
  if ((unread || reloadDue || scanning()) && !document.hidden) pollTimer = setTimeout(pollOnce, 2000);
 };
 // Someone is filling in the upload form or a search: the page is not read again under their hands.
 const busy = () => {
  const upload = document.querySelector('#upload'), field = document.activeElement;
  return Boolean(upload && upload.open || dialog && dialog.open || field && ['INPUT', 'SELECT', 'TEXTAREA'].includes(field.tagName));
 };
 // A scan that ended (also one too short for a poll to see) reads the page again, at once or as soon as nobody is typing.
 const applyState = (data, started = false) => {
  const was = scanning(), ended = data.status !== 'scanning' && (was || started);
  unread = false;
  if (ended && !busy()) { reloadWith({}); return; }
  reloadDue = ended;                                       // a new scan is followed again, and its end reads the page
  if (was && data.status === 'scanning') {
   const text = slot.querySelector('[data-bw-folder-progress-text]');
   if (text && data.found > 0) text.textContent = `Scanning the instruction folder · ${Number(data.found).toLocaleString('en-US')} ${data.found === 1 ? 'PDF' : 'PDFs'} so far`;
  } else {
   const held = slot.contains(document.activeElement);
   slot.innerHTML = data.html;
   if (held) focusHeading();
  }
  schedulePoll();
 };
 const pollOnce = async () => {
  if (reloadDue) {
   if (busy()) schedulePoll(); else reloadWith({});
   return;
  }
  try {
   applyState(await Request.read(stateUrl, { task: 'read' }), unread);
   failedPolls = 0;
  } catch (error) {
   failedPolls += 1;
   if (error.login || failedPolls >= FAILED_POLLS) failed(error, 'read');
   else schedulePoll();
  }
 };

 const rowsOf = async (which, offset) => Request.read(
  `${filesUrl}?${new URLSearchParams({ which, offset, limit: 30 })}`, { as: 'text', task: 'read' });
 const appendRows = (list, html, oldMore) => {
  const tpl = document.createElement('template');
  tpl.innerHTML = html;
  const rows = Array.from(tpl.content.querySelectorAll('.bw-folder-file'));
  const more = tpl.content.querySelector('[data-bw-folder-more]');
  for (const row of rows) list.appendChild(row);
  if (oldMore) oldMore.remove();
  if (more) list.after(more);
  return rows;
 };
 const loadMore = async (wrap) => {
  const btn = wrap.querySelector('[data-bw-folder-more-btn]'), which = wrap.dataset.which;
  btn.disabled = true;
  try {
   const rows = appendRows(slot.querySelector(`[data-bw-folder-list="${which}"]`), await rowsOf(which, wrap.dataset.offset), wrap);
   if (rows.length) { rows[0].tabIndex = -1; rows[0].focus({ preventScroll: true }); }
  } catch (error) {
   btn.disabled = false;
   failed(error, 'read');
  }
 };
 const loadFold = async (fold) => {
  if (fold.dataset.loaded === '1') return;
  fold.dataset.loaded = '1';
  const which = fold.dataset.bwFolderFold;
  try {
   appendRows(fold.querySelector(`[data-bw-folder-list="${which}"]`), await rowsOf(which, 0), null);
  } catch (error) {
   fold.dataset.loaded = '';
   failed(error, 'read');
  }
 };

 const closeDialog = () => {
  clearTimeout(searchTimer);
  searchTurn += 1;
  dialog.close();
  activeAssignUrl = null;
  if (activeTrigger) activeTrigger.focus();
  activeTrigger = null;
 };
 const clearPicks = (message) => {
  picks.replaceChildren();
  picks.hidden = true;
  searchMsg.textContent = message || '';
  searchMsg.hidden = !message;
  assignBtn.disabled = true;
 };
 const openDialog = (trigger) => {
  activeTrigger = trigger;
  activeAssignUrl = trigger.dataset.assignUrl;
  sheetSub.textContent = [trigger.dataset.fileName, trigger.dataset.fileFolder].filter(Boolean).join(' · ');
  searchInput.value = '';
  clearPicks();
  dialog.showModal();
  searchInput.focus();
 };
 const pick = (item) => {
  const label = Request.el('label', null, 'bw-folder-pick'), radio = Request.el('input'), text = Request.el('span');
  radio.type = 'radio';
  radio.name = 'bw_folder_pick';
  radio.value = item.number;
  const picture = Request.el(item.image ? 'img' : 'span', null, item.image ? '' : 'bw-folder-pick-ph');
  if (item.image) { picture.src = `/manage/images/${item.image}?w=320`; picture.alt = ''; }
  text.append(Request.el('span', item.number, 'bw-folder-mono'), Request.el('b', item.name));
  const facts = [item.theme, item.year].filter(Boolean).join(' · ');
  if (facts) text.append(Request.el('small', facts));
  label.append(radio, picture, text);
  return label;
 };
 const runSearch = async () => {
  const query = searchInput.value.trim(), turn = searchTurn += 1;
  if (!query) { clearPicks(); return; }
  try {
   const data = await Request.read(`${searchUrl}?${new URLSearchParams({ q: query })}`, { task: 'read' });
   if (turn !== searchTurn) return;
   clearPicks(data.items.length ? '' : 'No matching sets.');
   for (const item of data.items) picks.appendChild(pick(item));
   picks.hidden = !data.items.length;
  } catch (error) {
   if (turn === searchTurn) clearPicks(Request.say(error, 'read'));
  }
 };

 const post = (form) => Request.send(form.action, new FormData(form), { task: 'once' });
 root.addEventListener('click', (event) => {
  const more = event.target.closest('[data-bw-folder-more-btn]');
  if (more) { loadMore(more.closest('[data-bw-folder-more]')); return; }
  const choose = event.target.closest('[data-bw-folder-choose]');
  if (choose) openDialog(choose);
 });
 root.addEventListener('toggle', (event) => {
  const fold = event.target;
  if (fold.matches && fold.matches('[data-bw-folder-fold]') && fold.open) loadFold(fold);
 }, true);
 root.addEventListener('submit', async (event) => {
  const form = event.target, scan = form.matches('[data-bw-folder-scan-form]');
  if (!scan && !form.matches('[data-bw-folder-form]')) return;
  event.preventDefault();
  const btn = form.querySelector('button[type="submit"]');
  btn.disabled = true;
  try {
   const data = await post(form);
   if (!scan) { reloadWith({ message: data.message, event: data.event_id }); return; }
   // The scan runs: a state read that fails is a failed poll, and the button stays off.
   failedPolls = 0;
   reloadDue = false;
   unread = true;
   stopPolling();
   await pollOnce();
   if (!unread) focusHeading();
  } catch (error) {
   btn.disabled = false;
   failed(error, scan ? 'read' : 'once');
  }
 });
 undoBtn.addEventListener('click', async () => {
  if (lastEventId == null) return;
  undoBtn.disabled = true;
  try {
   const data = await Request.send(undoUrl, { event_id: lastEventId }, { csrf, task: 'add-undo' });
   reloadWith({ message: data.message || 'Undone' });
  } catch (error) {
   showNote(Request.say(error, 'add-undo'), lastEventId);
  } finally {
   undoBtn.disabled = false;
  }
 });

 if (dialog) {
  sheetClose.addEventListener('click', closeDialog);
  dialog.addEventListener('cancel', (event) => { event.preventDefault(); closeDialog(); });
  dialog.addEventListener('click', (event) => { if (event.target === dialog) closeDialog(); });
  searchInput.addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 200); });
  picks.addEventListener('change', () => { assignBtn.disabled = false; });
  assignBtn.addEventListener('click', async () => {
   const chosen = picks.querySelector('input[name="bw_folder_pick"]:checked');
   if (!chosen || !activeAssignUrl) return;
   assignBtn.disabled = true;
   const data = new FormData();
   data.append('number', chosen.value);
   try {
    const answer = await Request.send(activeAssignUrl, data, { csrf, task: 'once' });
    reloadWith({ message: answer.message, event: answer.event_id });
   } catch (error) {
    searchMsg.textContent = Request.say(error, 'once');
    searchMsg.hidden = false;
    assignBtn.disabled = false;
   }
  });
 }

 document.addEventListener('visibilitychange', () => { if (document.hidden) stopPolling(); else schedulePoll(); });
 showKept();
 schedulePoll();
})();
