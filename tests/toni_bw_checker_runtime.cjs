const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const context={window:{},document:{addEventListener(){}}};
vm.runInNewContext((fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-request.js'),'utf8')+fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-checker.js'),'utf8')),context);
const {progress,summary,cells,apply,merge,Queue,keyCommand,stepNeed,missGap}=context.window.BrickChecker;
const make=()=>({rows:[{token:'p:1',kind:'part',quantity:4,missing:0},{token:'p:2',kind:'part',quantity:2,missing:0},{token:'m:1',kind:'figure',quantity:1,missing:0},{token:'p:3',kind:'spare',quantity:1,missing:1,color_name:'Red',item_no:'b'},{token:'p:4',kind:'spare',quantity:3,missing:0,color_name:'Blue',item_no:'a'}],session:{id:'session',order:['p:1','p:2','m:1'],cursor:0,answers:{},misses:[],undo:[],spares:null,sort:'inventory'}});
const plain=x=>JSON.parse(JSON.stringify(x));
const state=make();
assert.deepEqual(plain(progress(state)),{found:0,missing:0,skipped:0,remaining:3});
{ // #489 (Argon review): a copy a pull labelled counts every line as checked before any session, as its bars do
  const labelled=make();labelled.session=null;labelled.copy={checked_by:'rebrickable'};   // the landing screen: no session yet
  assert.deepEqual(plain(progress(labelled)),{found:3,missing:0,skipped:0,remaining:0});
  assert.equal(summary(labelled).pieces,summary(labelled).total);
  const figure=make();figure.session=null;figure.copy={checked_by:'rebrickable'};figure.figure={id:'f1'};   // a figure's parts check: the label covers the set's list, never a figure's components
  assert.deepEqual(plain(progress(figure)),{found:0,missing:0,skipped:0,remaining:3});
  assert.equal(summary(figure).pieces,0);
}
apply(state,{action:'answer',token:'p:1',found:3});
assert.equal(state.rows[0].missing,1);assert.equal(state.session.cursor,1);
apply(state,{action:'skip',token:'p:2'});
apply(state,{action:'answer',token:'m:1',found:0});
assert.deepEqual(plain(progress(state)),{found:0,missing:2,skipped:1,remaining:0});
assert.deepEqual(plain(state.session.misses),['m:1','p:1']);
apply(state,{action:'found_one',token:'p:1'});assert.equal(state.rows[0].missing,0);
assert.deepEqual(plain(state.session.misses),['m:1']);   // #383: a part found in full leaves Missing so far
apply(state,{action:'answer',token:'p:1',found:3});assert.deepEqual(plain(state.session.misses),['p:1','m:1']);   // and a new miss goes back on top
{ // R3-02: "142 of 375 parts" counts the pieces of the answered part lines, and the strip is one cell per line, never one per piece.
 const s=make(), before=plain(summary(s));
 assert.deepEqual([before.pieces,before.total,before.lines,before.figures],[0,6,3,true]);
 apply(s,{action:'answer',token:'p:1',found:3});apply(s,{action:'skip',token:'p:2'});
 const after=plain(summary(s));
 assert.deepEqual([after.pieces,after.total,after.missing,after.skipped,after.remaining],[4,6,1,1,1]);   // a skipped line is still to check; its pieces are not counted
 const cursor=s.session.cursor;apply(s,{action:'set_count',token:'p:1',found:4});
 assert.equal(s.rows[0].missing,0);assert.equal(s.session.cursor,cursor,'editing a listed line leaves the cursor where it is');assert.deepEqual(plain(s.session.misses),['m:1'].filter(t=>s.session.misses.includes(t)));
 const frame=plain(cells({found:54,missing:4,skipped:0,remaining:73}));
 assert.equal(frame.marks.length,131);assert.equal(frame.per,1);assert.equal(frame.marks.slice(0,54).join(''),'f'.repeat(54));assert.equal(frame.marks.slice(54,58).join(''),'mmmm');assert.equal(frame.marks.slice(58).join(''),'u'.repeat(73));
 const big=plain(cells({found:600,missing:10,skipped:0,remaining:290}));
 assert(big.marks.length<=240);assert.equal(big.per,4);assert.equal(big.marks[0],'f');assert.equal(big.marks[big.marks.length-1],'u');   // 900 lines stay a strip of at most 240 cells
}
{ // #213: Found 1 in the sidebar, or answering a listed part again, keeps its place in Missing so far; only a new miss goes on top.
  const kept=make();
  apply(kept,{action:'answer',token:'p:1',found:1});apply(kept,{action:'answer',token:'m:1',found:0});
  assert.deepEqual(plain(kept.session.misses),['m:1','p:1']);
  apply(kept,{action:'found_one',token:'p:1'});assert.equal(kept.rows[0].missing,2);
  assert.deepEqual(plain(kept.session.misses),['m:1','p:1']);
  apply(kept,{action:'answer',token:'p:1',found:2});
  assert.deepEqual(plain(kept.session.misses),['m:1','p:1']);
  apply(kept,{action:'answer',token:'p:2',found:0});
  assert.deepEqual(plain(kept.session.misses),['p:2','m:1','p:1']);
}
apply(state,{action:'select',token:'p:2'});assert.equal(state.session.cursor,1);
apply(state,{action:'back'});assert.equal(state.session.cursor,0);
apply(state,{action:'next'});assert.equal(state.session.cursor,1);
for(const [key,result] of [['f',{action:'answer',count:4}],['m',{action:'missing'}],['s',{action:'skip'}],['z',{action:'undo'}],['ArrowLeft',{action:'back'}],['ArrowRight',{action:'next'}],['Enter',{action:'next'}],['9',{count:4}],['1',{count:1}]])assert.deepEqual(plain(keyCommand(key,false,true,4)),result);
assert.equal(keyCommand('f',true,true,4),null);assert.equal(keyCommand('f',false,true,null),null);
assert.deepEqual(plain(keyCommand('z',true,false,null)),{action:'undo'});
assert.equal(keyCommand('m',false,false,4),null);
// Offline spare order uses the server's group/size positions, including Other and ties.
{
 const grouped=make();grouped.session.sort='group';
 grouped.rows.push({token:'p:5',kind:'spare',group_order:1},{token:'p:6',kind:'spare',group_order:3});
 grouped.rows[3].group_order=4;grouped.rows[4].group_order=2;
 apply(grouped,{action:'spares',include:true});
 assert.deepEqual(plain(grouped.session.order).slice(3),['p:5','p:4','p:6','p:3']);
 const unknown=make();unknown.session.sort='old-mode';apply(unknown,{action:'spares',include:true});
 assert.deepEqual(plain(unknown.session.order).slice(3),['p:3','p:4']);
}
// Missing group ranks use quantity and token ties, including a mixed ranked/unranked pair.
{
 for (const ranked of [false,true]) {
  const fallback=make();fallback.session.sort='group';
  if(ranked) fallback.rows[3].group_order=0;
  apply(fallback,{action:'spares',include:true});
  assert.deepEqual(plain(fallback.session.order).slice(3),['p:4','p:3']);
 }
 const tied=make();tied.session.sort='group';tied.rows[3].quantity=3;
 tied.rows[3].token='p:z';tied.rows[4].token='p:a';
 apply(tied,{action:'spares',include:true});
 assert.deepEqual(plain(tied.session.order).slice(3),['p:a','p:z']);
}
// Answering one spare merges a subset delta without changing either spare's inventory ranks.
{
 const full=make();full.session.sort='group';
 full.rows[3].group_order=4;full.rows[3].largest_order=3;
 full.rows[4].group_order=2;full.rows[4].largest_order=1;
 apply(full,{action:'spares',include:true});
 const answered=plain(full);apply(answered,{action:'answer',token:'p:3',found:1});
 const result={partial:true,session:answered.session,rows:[{token:'p:3',missing:0,checked:1}]};
 const updated=merge(full,result);
 assert.deepEqual(plain(updated.rows.filter(r=>r.kind==='spare').map(r=>[r.group_order,r.largest_order])),[[4,3],[2,1]]);
 updated.session.order=updated.session.order.slice(0,3);
 apply(updated,{action:'spares',include:true});
 assert.deepEqual(plain(updated.session.order).slice(3),['p:4','p:3']);
}
// 4.8a: the last step asks about spares; "No" keeps them out of the sequence.
{
 const no=make();apply(no,{action:'spares',include:false});
 assert.equal(no.session.spares,'no');assert.deepEqual(plain(no.session.order),['p:1','p:2','m:1']);
 const yes=make();apply(yes,{action:'spares',include:true});
 assert.equal(yes.session.spares,'yes');assert.deepEqual(plain(yes.session.order),['p:1','p:2','m:1','p:3','p:4']);
 const largest=make();largest.session.sort='largest';apply(largest,{action:'spares',include:true});
 assert.deepEqual(plain(largest.session.order).slice(3),['p:4','p:3']);
 const colour=make();colour.session.sort='colour';apply(colour,{action:'spares',include:true});
 assert.deepEqual(plain(colour.session.order).slice(3),['p:4','p:3']);
 // Spares are never counted in the progress strip.
 assert.deepEqual(plain(progress(yes)),{found:0,missing:0,skipped:0,remaining:3});
}
// Save deltas preserve unchanged rows and GET images, including ordered replay.
const full=make();full.copy={id:'copy',image:77,set_checked:false};full.rows[0].image=42;
const delta={partial:true,copy:{set_checked:true},session:plain(full.session),rows:[{token:'p:1',missing:2}]};
const merged=merge(full,delta);
assert.equal(merged.rows.length,5);assert.equal(merged.rows[0].image,42);assert.equal(merged.rows[0].missing,2);
assert.equal(merged.copy.image,77);assert.equal(merged.copy.set_checked,true);assert.equal(merged.session.set_checked,undefined);
assert.equal(full.rows[0].missing,0);
(async()=>{
 const bytes=new Map();const storage={getItem:k=>bytes.get(k)||null,setItem:(k,v)=>bytes.set(k,v)};
 let online=false;const sent=[],updates=[];
 const send=async p=>{if(!online)throw Error('offline');sent.push(p.operation);return p.operation;};
 const queue=new Queue(storage,'copy',send,(...a)=>updates.push(a));
 queue.add({action:'answer',operation:'one'});queue.add({action:'answer',operation:'two'});
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(queue.items.length,2);assert.equal(updates[0][2].message,'offline');
 const restored=new Queue(storage,'copy',send,(...a)=>updates.push(a));
 assert.equal(restored.items.length,2);online=true;await restored.flush();
 assert.deepEqual(sent,['one','two']);assert.equal(storage.getItem('copy'),'[]');
 const blocked=new Queue(storage,'blocked',async()=>{throw Error('changed elsewhere');},()=>{});
 blocked.add({action:'answer',operation:'three'});blocked.add({action:'undo',operation:'four'});
 await new Promise(resolve=>setImmediate(resolve));assert.equal(blocked.items.length,2);
 const full=new Queue({getItem:()=>null,setItem:()=>{throw Error('full');}},'full',send,()=>{});
 assert.throws(()=>full.add({operation:'lost'}),/full/);assert.equal(full.items.length,0);
 let release;const sequential=new Queue(storage,'slow',p=>new Promise(resolve=>{release=()=>resolve(p);}),()=>{});
 sequential.add({operation:'slow'});sequential.flush();assert(sequential.running);assert.equal(sequential.items.length,1);release();await new Promise(resolve=>setImmediate(resolve));assert.equal(sequential.items.length,0);
 console.log('Brick Work checker model, keyboard and ordered offline queue passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// Mount the real screen against a small DOM, then exercise the actual handlers.
class Element {
 constructor(tag='div'){this.tagName=tag.toUpperCase();this.dataset={};this.style={};this.children=[];this.handlers={};this.textContent='';this.hidden=false;this.disabled=false;this._value='';}
 append(...nodes){this.children.push(...nodes);}
 appendChild(node){this.children=this.children.filter(n=>n!==node);this.children.push(node);return node;}
 replaceChildren(...nodes){this.children=nodes;}
 prepend(...nodes){this.children.unshift(...nodes);}
 addEventListener(type,fn){this.handlers[type]=fn;}
 setAttribute(name,value){this[name]=value;}
 get value(){return this._value||this.children.find(n=>n.tagName==='OPTION')?.value||'';}
 set value(value){this._value=value;}
 get selectedOptions(){return this.children.filter(n=>n.tagName==='OPTION'&&n.value===this.value);}
 querySelectorAll(selector){const m=/\[data-([\w-]+)/.exec(selector);const key=m?.[1].replace(/-([a-z])/g,(_,c)=>c.toUpperCase());const all=this.children.flatMap(n=>[n,...n.querySelectorAll(selector)]);const value=/="([^"]+)"/.exec(selector)?.[1];return all.filter(n=>key?Object.hasOwn(n.dataset,key)&&(value===undefined||n.dataset[key]===value):selector[0]==='#'?n.id===selector.slice(1):n.tagName===selector.toUpperCase());}
 querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
 focus(){this.focused=true;}
 click(){this.handlers.click?.({preventDefault(){}});}
 closest(){return this;}
 get text(){return this.textContent+' '+this.children.map(n=>n.text).join(' ');}
}
// The default chooser excludes flagged copies even during an unfinished check.
{
 const root=new Element();root.dataset.copyChooser='';
 const field=(tag,key,value,options=[])=>{const n=new Element(tag);n.dataset[key]='';n.value=value;for(const v of options){const o=new Element('option');o.value=v;o.textContent=v;n.append(o);}root.append(n);return n;};
 const search=field('input','checkSearch','');const filter=field('select','filter','unchecked',['all','progress','unchecked']);const sort=field('select','checkSort','largest',['largest','number']);const direction=field('select','checkOrder','asc',['asc','desc']);
 const caption=field('p','sortCaption','');
 const headline=field('h1','choiceHeadline','');
 const entries=field('div','listRows','');field('div','chips','');field('p','checkCount','');const none=field('p','noMatch','');const fallback=field('button','checkAllFallback','');const allCopies=new Element('button');allCopies.dataset.checkAllCopies='';
 for(const [number,count,state,checked] of [['small',1,'unchecked','false'],['flagged',999,'progress','true'],['large',20,'unchecked','false'],['active',2,'progress','false'],['finished',4,'checked','true'],['finished-unchecked',5,'unchecked','false']]){const r=new Element('a');r.dataset={listRow:'',number,name:number,count,state,checked};entries.append(r);}
 const sections={};for(const group of ['progress','unchecked','checked']){const section=new Element();section.dataset.copySection=group;const count=new Element();count.dataset.sectionCount='';const container=new Element();container.dataset.sectionRows='';section.append(count,container);sections[group]=section;}
 for(const row of [...entries.children])sections[row.dataset.state].querySelector('[data-section-rows]').append(row);entries.replaceChildren(...Object.values(sections));sections.unchecked.append(allCopies);
 const filterPanel=field('div','checkFilterPanel','');filterPanel.hidden=true;filterPanel.append(filter);const toggle=field('button','checkFilters','');
 let loaded;const browser={window:{},document:{addEventListener:(k,fn)=>loaded=fn,createElement:t=>new Element(t),querySelectorAll:()=>[root],querySelector:()=>null}};
 vm.runInNewContext((fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-request.js'),'utf8')+fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-checker.js'),'utf8')),browser);loaded();
 assert.deepEqual(entries.querySelectorAll('[data-list-row]').filter(r=>!r.hidden).map(r=>r.dataset.number),['active','large','finished-unchecked','small']);
 assert.equal(root.querySelector('[data-check-count]').textContent,'4 results');
 assert.equal(caption.textContent,'Largest first');
 const agreement=()=>{const visible=entries.querySelectorAll('[data-list-row]').filter(r=>!r.hidden);for(const group of ['progress','unchecked','checked'])assert.equal(Number(sections[group].querySelector('[data-section-count]').textContent),visible.filter(r=>r.dataset.state===group).length);const p=visible.filter(r=>r.dataset.state==='progress').length,u=visible.filter(r=>r.dataset.state==='unchecked').length;assert.equal(headline.textContent,`${p} ${p===1?'check':'checks'} in progress, ${u} ${u===1?'set':'sets'} not checked`);};
 agreement();
 for(const value of ['all','progress','unchecked'])for(const term of ['','active','flagged','finished','no match']){filter.value=value;search.value=term;search.handlers.input();agreement();}
 filter.value='unchecked';search.value='';search.handlers.input();
 direction.value='desc';direction.handlers.input();assert.equal(caption.textContent,'Smallest first');
 sort.value='number';sort.handlers.input();assert.equal(caption.textContent,'Number · descending');
 direction.value='asc';direction.handlers.input();assert.equal(caption.textContent,'Number');
 sort.value='largest';sort.handlers.input();
 search.value='large';search.handlers.input();assert.equal(entries.querySelectorAll('[data-list-row]').filter(r=>!r.hidden).length,1);search.value='';search.handlers.input();
 {// #1795: a search without a match says so, as text; a match or an empty search hides the line.
  assert.equal(none.hidden,true);
  search.value='<b>No</b> ';search.handlers.input();
  assert.equal(none.hidden,false);assert.equal(none.textContent,'Nothing matches “<b>No</b> ”.');assert.equal(none.innerHTML,undefined);
  assert.equal(root.querySelector('[data-check-count]').textContent,context.window.BrickFormatting.resultCount(0));
  search.value='large';search.handlers.input();assert.equal(none.hidden,true);assert.equal(none.textContent,'');
  search.value='';search.handlers.input();assert.equal(none.hidden,true);}
 toggle.handlers.click();assert.equal(filterPanel.hidden,false);assert.equal(filter.focused,true);root.handlers.keydown({key:'Escape',target:toggle});assert.equal(filterPanel.hidden,true);assert.equal(toggle.focused,true);
 assert.equal(root.querySelector('[data-chips]').children.length,0);assert.equal(allCopies.hidden,false);assert.equal(fallback.hidden,true);allCopies.handlers.click();assert.equal(filter.value,'all');assert.equal(allCopies.hidden,true);assert.equal(root.querySelector('[data-chips]').children.length,0);agreement();
 {// Nothing visible in the unchecked section: the section button goes with it, the fallback stays reachable.
  filter.value='unchecked';search.value='no such copy';filter.handlers.input();
  assert.equal(sections.unchecked.hidden,true);assert.equal(allCopies.hidden,true);assert.equal(fallback.hidden,false);
  fallback.handlers.click();assert.equal(filter.value,'all');assert.equal(fallback.hidden,true);
  search.value='';filter.handlers.input();}
 assert.equal(entries.querySelectorAll('[data-list-row]').filter(r=>!r.hidden).length,6);
 filter.value='progress';filter.handlers.input();assert.equal(entries.querySelectorAll('[data-list-row]').filter(r=>!r.hidden).length,2);assert.equal(sections.unchecked.hidden,true);assert.equal(sections.progress.querySelector('[data-section-count]').textContent,2);
 filter.value='all';sort.value='name';filter.handlers.input();assert.equal(caption.textContent,'Name');assert.deepEqual(sections.unchecked.querySelectorAll('[data-list-row]').map(r=>r.dataset.number),['finished-unchecked','large','small']);
}
(async()=>{
 const root=new Element();root.id='bw-checker';root.dataset={checkStage:'running',endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'};
 const initial=make();initial.copy={id:'copy',completeness_source:'manual'};
 const stateEl=new Element('script');stateEl.dataset.checkState='';stateEl.textContent=JSON.stringify(initial);root.append(stateEl);
 for(const key of ['copyStatus','checkBody','stage','history','progress','legend','chkBig','chkCellsLabel','chkTag']){const n=new Element();n.dataset[key]='';root.append(n);}
 const feedback=new Element();feedback.dataset.saveFeedback='';root.children.unshift(feedback);
 for(const key of ['saveStatus','saveUndo','retry']){const n=new Element(key==='saveStatus'?'span':'button');n.dataset[key]='';n.hidden=key!=='saveStatus';if(key==='saveUndo')n.dataset.action='undo';feedback.append(n);}
 const undoButton=feedback.querySelector('[data-save-undo]');
 initial.rows[0].name='Plate 2 x 4';initial.rows[0].item_no='3020';initial.rows[0].color_name='Tan';
 initial.rows[1].name='98313';initial.rows[1].item_no='98313';initial.rows[1].color_name='Pearl Dark Gray';
 initial.rows[2].name='';initial.rows[2].item_no='figure-1';
 stateEl.textContent=JSON.stringify(initial);
 const timers=new Map();let timerId=0;
 const handlers={};const data=new Map();let server=plain(initial),receipt=0;
 const browser={window:{addEventListener(){}},document:{addEventListener:(k,fn)=>handlers[k]=fn,createElement:t=>new Element(t),querySelector:s=>s==='#bw-checker'?root:null,querySelectorAll:()=>[]},
 localStorage:{getItem:k=>data.get(k)||null,setItem:(k,v)=>data.set(k,v)},crypto:{randomUUID:()=>String(++receipt)},setTimeout:(fn,ms)=>{const id=++timerId;timers.set(id,{fn,ms});return id;},clearTimeout:id=>timers.delete(id),
 fetch:async(url,options)=>{const payload=JSON.parse(options.body);if(payload.action==='undo')throw Error('offline');apply(server,payload);if(payload.action==='finish')server.copy.completeness='complete';server.session.undo.push(receipt);return {ok:true,json:async()=>({state:{partial:true,copy:plain(server.copy),session:plain(server.session),rows:server.rows.filter(r=>r.token===payload.token).map(r=>plain(r))}})};}};
 vm.runInNewContext((fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-request.js'),'utf8')+fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-checker.js'),'utf8')),browser);handlers.DOMContentLoaded();
  const stage=root.querySelector('[data-stage]');assert(stage.text.includes('Found ×4'));assert(stage.text.includes('Part line 1'));
 // R3-02: the answer card is its own .b-prime scope: head, picture, Need beside the name block, the old stepper, Missing, Back / Skip / Undo.
 const card=()=>stage.children[0].children[0], block=()=>card().children[2].children[1];
 assert.equal(stage.children[0].className,'bp-chk b-prime');
 assert.deepEqual([block().children[0].textContent,block().children[1].children.map(n=>n.textContent).join('|')],['Plate 2\u00a0×\u00a04','Tan|3020']);   // the card shows a name as every name does: × and the tail kept together (#630)
 assert.equal(block().style.backgroundColor,undefined,'no colour in the test data: the plain block');
 assert(block().className.includes('chk-plain'));
 assert.equal(root.querySelector('[data-toast]'),null);
 assert(root.children.indexOf(feedback)<root.children.indexOf(stage),'Top status precedes the part heading');
 const template=fs.readFileSync(require('node:path').join(__dirname,'../templates/web/toni/web/bw_checker.html'),'utf8');
 assert(!template.includes('data-toast'));
 assert(template.indexOf('data-save-feedback')<template.indexOf('data-stage'));
 const css=fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-checker.css'),'utf8');
 assert(!css.includes('.check-toast'));
 // The frame has no row for the message (R3-02), so the bar is hidden while empty and floats at the top right of the page, beside the label, while it shows; nothing sticks to the stepper.
 assert(!/\.check-stepper\{[^}]*position:(?:sticky|fixed|absolute)/.test(css));assert(/data-bp-checker\] \.check-save-feedback \{ position:absolute/.test(css));
 assert(!root.querySelector('[data-legend]').text.includes('to go'));
 const click=action=>{const target=root.querySelectorAll('[data-action]').find(b=>b.dataset.action===action&&!b.disabled);assert(target,'Action '+action+' exists');root.handlers.click({target});};
 const primaryAnswer=stage.querySelectorAll('[data-action]').find(n=>n.dataset.action==='answer');
 assert.equal(primaryAnswer.className,'btn chk-found');
 assert.equal(card().children[2].children[0].children[1].textContent,'4');   // Need 4
 assert(!stage.text.includes('4 required'));
 const missingButton=stage.querySelectorAll('[data-action]').find(n=>n.dataset.action==='missing');
 assert.equal(missingButton.className,'btn sec chk-missing');
 const nav=()=>card().children.find(n=>n.className==='chk-nav').children.map(n=>n.textContent);
 assert.deepEqual(nav(),['Back','Skip for later']);   // #1795: nothing to undo yet
 const history=root.querySelector('[data-history]');
 assert(history.text.includes('Checked so far'));assert(history.text.includes('Nothing checked yet.'));
 assert.equal(history.querySelectorAll('SELECT').length,0);
 assert.equal(history.querySelectorAll('INPUT').length,0);
 assert(!history.text.includes('results'));
 assert(!/[−–-]\d/.test(stage.text+' '+root.querySelector('[data-history]').text));
 click('decrease');assert(stage.text.includes('Found ×3'));click('answer');
 await new Promise(resolve=>setImmediate(resolve));assert.equal(server.rows[0].missing,1);assert.equal(server.rows[0].checked,1);assert(history.text.includes('Missing · larger, so the count stays editable'));assert(history.text.includes('1 missing'));assert.equal(history.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='set_count').length,2);assert(stage.text.includes('Found ×2'));
 // #649: the stepper of a missing line counts what was found (need 4, 1 missing: "3 found"); − is one fewer found, + one more found, 0 to the need
 {const steps=()=>history.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='set_count');const [less,more]=steps();
  assert.deepEqual([less.textContent,less.dataset.delta,less['aria-label'].startsWith('One fewer found'),less.disabled],['−','1',true,false]);
  assert.deepEqual([more.textContent,more.dataset.delta,more['aria-label'].startsWith('One more found'),more.disabled],['+','-1',true,false]);
  const mid=history.querySelectorAll('SPAN').find(n=>n.className==='chk-found-n');assert.equal(mid.textContent,'3');assert.equal(mid.children[0].textContent,' found');   // the real DOM reads "3 found", with the space
 assert.equal(mid.text.replace(/\s+/g,' ').trim(),'3 found');
  root.handlers.click({target:less});await new Promise(resolve=>setImmediate(resolve));assert.equal(server.rows[0].missing,2);   // one fewer found = one more missing
  assert.equal(history.querySelectorAll('SPAN').find(n=>n.className==='chk-found-n').text.replace(/\s+/g,' ').trim(),'2 found');
  root.handlers.click({target:steps()[1]});await new Promise(resolve=>setImmediate(resolve));assert.equal(server.rows[0].missing,1);   // and back
  assert.equal(history.querySelectorAll('SPAN').find(n=>n.className==='chk-found-n').text.replace(/\s+/g,' ').trim(),'3 found');
  for(let n=0;n<3;n++){root.handlers.click({target:steps()[0]});await new Promise(resolve=>setImmediate(resolve));}   // down to 0 found: − stops there
  assert.equal(server.rows[0].missing,4);assert.equal(steps()[0].disabled,true);assert.equal(steps()[1].disabled,false);
  assert.equal(history.querySelectorAll('SPAN').find(n=>n.className==='chk-found-n').text.replace(/\s+/g,' ').trim(),'0 found');
  for(let n=0;n<3;n++){root.handlers.click({target:steps()[1]});await new Promise(resolve=>setImmediate(resolve));}
  assert.equal(server.rows[0].missing,1);}
 assert.deepEqual(nav(),['Back','Skip for later','Undo']);
 assert.equal(undoButton.hidden,false);assert(root.querySelector('[data-save-status]').text.includes('Saved'));
 assert.equal(feedback.querySelector('[data-action]'),undoButton);
 assert.deepEqual([block().children[0].textContent,block().children[1].children.map(n=>n.textContent).join('|')],['98313','Pearl Dark Gray|98313']);
 const expiry=[...timers.values()].find(t=>t.ms===5000);assert(expiry);expiry.fn();
 assert.equal(undoButton.hidden,true);assert.equal(root.querySelector('[data-save-status]').textContent,'');
 const key=k=>handlers.keydown({key:k,target:new Element(),preventDefault(){}});
 key('m');await new Promise(resolve=>setImmediate(resolve));assert.equal(server.rows[1].missing,2);
 assert.equal(block().children[0].textContent,'figure-1');
 key('f');await new Promise(resolve=>setImmediate(resolve));assert.equal(server.rows[2].missing,0);
 // The final step: two buttons, "No" first, primary and focused; "Yes" outlined.
 assert(stage.text.includes('Include spare parts?'));assert(!stage.text.includes('Spare pass'));
 const spareNo=stage.querySelectorAll('[data-action]').find(b=>b.dataset.action==='spares_no'),spareYes=stage.querySelectorAll('[data-action]').find(b=>b.dataset.action==='spares_yes');
 assert.equal(spareNo.textContent,'No, skip them');assert.equal(spareNo.className,'primary bw-primary');assert.equal(spareNo.focused,true);
 assert.equal(spareYes.textContent,'Yes, check them');assert(!spareYes.className);
 assert(!/[−–-]\d/.test(stage.text));
 click('spares_yes');await new Promise(resolve=>setImmediate(resolve));assert.equal(server.session.spares,'yes');assert(stage.text.includes('Spare pass'));
 key('s');await new Promise(resolve=>setImmediate(resolve));assert(stage.text.includes('Spare pass'));
 key('s');await new Promise(resolve=>setImmediate(resolve));assert(stage.text.includes('Found one in the pile?'));assert(stage.text.includes('Done · 3 still missing'));assert(!/[−–-]\d/.test(stage.text));assert(stage.text.includes('missing of'));
 click('found_one');await new Promise(resolve=>setImmediate(resolve));assert(stage.text.includes('Done · 2 still missing'));
 click('finish_view');assert(stage.text.includes('Set is checked'));assert(stage.text.includes('Your manual completeness stays unchanged.'));
 assert(root.querySelector('[data-copy-status]').hidden);click('finish');await new Promise(resolve=>setImmediate(resolve));assert(stage.text.includes('Check saved'));assert(root.querySelector('[data-copy-status]').text.includes('Complete'));assert(!root.querySelector('[data-copy-status]').hidden);
 key('z');await new Promise(resolve=>setImmediate(resolve));assert.equal(root.querySelector('[data-save-status]').textContent,'No connection. It is not certain whether this was undone. Press Undo again.');assert.equal(root.querySelector('[data-retry]').hidden,false);
 console.log('Brick Work checker mounted screens, count actions, passes, finish and offline feedback passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// 4.8a: the default "No" skips the spare pass, a copy without spares never sees the
// step, and the figure stepper reuses the same machinery without touching the set.
// `onPayload` may return a response of its own; `keeps` says which storage keys the device really stores.
function boot(initial, dataset, onPayload, stored = {}, keeps = () => true) {
 const root=new Element();root.id='bw-checker';root.dataset={checkStage:dataset.landing==='true'?'start':'running',...dataset};
 const restartNote=new Element('p');restartNote.dataset.restartNote='';root.append(restartNote);
 const stateEl=new Element('script');stateEl.dataset.checkState='';stateEl.textContent=JSON.stringify(initial);root.append(stateEl);
 for(const key of ['copyStatus','checkBody','stage','history','progress','legend','chkBig','chkCellsLabel','chkTag']){const n=new Element();n.dataset[key]='';root.append(n);}
 const feedback=new Element();feedback.dataset.saveFeedback='';root.children.unshift(feedback);
 for(const key of ['saveStatus','saveUndo','retry']){const n=new Element(key==='saveStatus'?'span':'button');n.dataset[key]='';n.hidden=key!=='saveStatus';if(key==='saveUndo')n.dataset.action='undo';feedback.append(n);}
 if(root.dataset.checkStage==='start'){
  const start=new Element();start.dataset.start='';root.append(start);
  const resume=new Element('a');resume.dataset.resume='';start.append(resume);
  const done=new Element('span');done.dataset.entriesDone='';done.textContent='server count';start.append(done);
 }
 const handlers={},data=new Map(Object.entries(stored)),sent=[];let server=plain(initial),receipt=0;
 const browser={window:{addEventListener(){}},document:{addEventListener:(k,fn)=>handlers[k]=fn,createElement:t=>new Element(t),querySelector:s=>s==='#bw-checker'?root:null,querySelectorAll:()=>[]},
  localStorage:{getItem:k=>data.get(k)||null,setItem:(k,v)=>{if(keeps(k))data.set(k,v);}},crypto:{randomUUID:()=>String(++receipt)},setTimeout:()=>0,clearTimeout(){},
  fetch:async(url,options)=>{const payload=JSON.parse(options.body);sent.push({url,payload});apply(server,payload);const own=onPayload?.(server,payload);if(own)return own;server.session.undo.push(receipt);return {ok:true,json:async()=>({state:{partial:true,copy:plain(server.copy),session:plain(server.session),rows:[]}})};}};
 vm.runInNewContext((fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-request.js'),'utf8')+fs.readFileSync(require('node:path').join(__dirname,'../static/web/toni/bw-checker.js'),'utf8')),browser);handlers.DOMContentLoaded();
 const stage=root.querySelector('[data-stage]');
 const click=action=>{const target=root.querySelectorAll('[data-action]').find(b=>b.dataset.action===action&&!b.disabled);assert(target,'Action '+action+' exists');root.handlers.click({target});};
 const settle=()=>new Promise(resolve=>setImmediate(resolve));
 return {root,stage,click,settle,sent,data,server:()=>server,key:key=>handlers.keydown({key,target:new Element(),preventDefault(){}})};
}
(async()=>{
 // "No" is the default: it moves on to the missing review without spare tokens.
 const withSpares=make();withSpares.copy={id:'copy',completeness_source:'derived'};
 withSpares.session.cursor=3;withSpares.session.answers={'p:1':'answered','p:2':'answered','m:1':'answered'};
 let screen=boot(withSpares,{endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'});
 assert(screen.stage.text.includes('Include spare parts?'));
 screen.click('spares_no');await screen.settle();
 assert.equal(screen.server().session.spares,'no');assert(!screen.stage.text.includes('Include spare parts?'));
 assert(screen.stage.text.includes('Found one in the pile?'));
 assert.deepEqual(screen.sent.map(x=>x.payload.action),['spares']);assert.equal(screen.sent[0].payload.include,false);
 // A copy without spare lines has no spare step.
 const none=make();none.rows=none.rows.filter(r=>r.kind!=='spare');none.copy={id:'copy',completeness_source:'derived'};
 none.session.cursor=3;none.session.answers={'p:1':'answered','p:2':'answered','m:1':'answered'};
 screen=boot(none,{endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'});
 assert(!screen.stage.text.includes('Include spare parts?'));assert(screen.stage.text.includes('Found one in the pile?'));
 // Figure stepper: its own endpoint, no set checkbox, no spare question, Done returns to the set.
 const figure={copy:{id:'copy',completeness_source:'derived'},figure:{id:3,item_type:'M',item_no:'fig-1',name:'Figure',quantity:1,missing:0},
  rows:[{token:'p:1',kind:'part',quantity:2,missing:0,name:'Hair',item_no:'h',color_name:'Black',parent_minifig:'fig-1'},{token:'p:2',kind:'part',quantity:1,missing:0,name:'Legs',item_no:'l',color_name:'Blue',parent_minifig:'fig-1'},
         {token:'p:9',kind:'spare',quantity:1,missing:0,name:'Spare',item_no:'s',color_name:'Red'}],
  session:{id:'fig-session',order:['p:1','p:2'],cursor:0,answers:{},misses:[],undo:[],spares:null,sort:'inventory'}};
 screen=boot(figure,{endpoint:'/check/copy/figure/M/fig-1',doneUrl:'/set?inventory=figures',imageUrl:'/images/0',unresolvedUrl:'/unresolved'});
 assert(screen.stage.text.includes('Part line 1 of 2'));
 screen.click('decrease');screen.click('answer');await screen.settle();
 assert.equal(screen.server().rows[0].missing,1);assert.equal(screen.sent[0].url,'/check/copy/figure/M/fig-1');
 screen.click('answer');await screen.settle();
 // Even with a spare line in the rows, a figure never asks the spare question.
 assert(!screen.stage.text.includes('Include spare parts?'));assert(screen.stage.text.includes('Found one in the pile?'));
 screen.click('finish_view');
 assert(!screen.stage.text.includes('Set is checked'));assert(screen.stage.text.includes('count on the figure, not on the set'));
 screen.click('finish');await screen.settle();
 assert.equal(screen.sent.at(-1).payload.checked,undefined);
 assert(screen.stage.text.includes('Figure parts checked'));assert(screen.stage.text.includes('unchanged'));
 const done=screen.stage.querySelectorAll('A').find(n=>n.textContent==='Done')||screen.stage.children.find(n=>n.textContent==='Done');
 assert.equal(done.href,'/set?inventory=figures');
 // A whole figure line links to its own parts and shows how many are missing.
 const wholeFigure=make();wholeFigure.copy={id:'copy',completeness_source:'derived'};
 Object.assign(wholeFigure.rows[2],{id:7,item_type:'M',item_no:'fig-1',name:'Figure',parts_lines:5,parts_missing:2});
 wholeFigure.session.cursor=2;
 screen=boot(wholeFigure,{endpoint:'/check/copy',figureUrl:'/check/copy/figure/0',imageUrl:'/images/0',unresolvedUrl:'/unresolved'});
 assert(screen.stage.text.includes('2 parts missing'));
 const link=screen.stage.children.flatMap(n=>[n,...n.querySelectorAll('A')]).find(n=>n.textContent==='Check figure parts');
 assert.equal(link.href,'/check/copy/figure/7');
 console.log('Brick Work spare question and figure stepper passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// C1: a saved check opens on the copy page; Resume only reveals the stage.
{
 const initial=make();initial.copy={id:'copy',completeness_source:'derived'};
 initial.session.cursor=1;initial.session.answers={'p:1':'answered'};
 const screen=boot(initial,{endpoint:'/check/copy',imageUrl:'/images/0',landing:'true'});
 assert.equal(screen.root.querySelector('[data-check-body]').hidden,true);
 assert.equal(screen.stage.children.length,0);
 screen.key('f');assert.equal(screen.sent.length,0);
 screen.root.querySelector('[data-resume]').click();
 assert.equal(screen.root.querySelector('[data-check-body]').hidden,false);
 assert.equal(screen.root.querySelector('[data-start]').hidden,true);
 assert(screen.stage.text.includes('Part line 2 of 3'));
 assert.equal(screen.sent.length,0);
 assert.equal(screen.server().session.cursor,1);
}

// Finished reloads use the server's start-card decision, even with run=1.
for(const figureMode of [false,true]) {
 const initial=make();initial.copy={id:'copy'};initial.session.finished=true;
 if(figureMode)initial.figure={id:3,item_type:'M',item_no:'fig-1'};
 const screen=boot(initial,{endpoint:'/check/copy',imageUrl:'/images/0',landing:'false',checkStage:'start'});
 assert.equal(screen.root.querySelector('[data-check-body]').hidden,true);
 assert.equal(screen.root.querySelector('[data-start]').hidden,false);
 assert.equal(screen.stage.children.length,0);
 screen.key('f');assert.equal(screen.sent.length,0);
}
// Mixed missing history counts entries, including figures, with unsigned totals.
{
 const initial=make();initial.copy={id:'copy'};
 initial.session.misses=['p:1','p:2','m:1'];initial.session.answers={'p:1':'answered','p:2':'answered','m:1':'answered'};initial.session.order=['p:1','p:2','m:1'];
 initial.rows.filter(r=>initial.session.misses.includes(r.token)).forEach(r=>r.missing=1);
 const screen=boot(initial,{endpoint:'/check/copy',imageUrl:'/images/0'});
 assert.equal(screen.root.querySelector('[data-history]').text.split('1 missing').length-1,3);   // three larger cards, each with its own stepper
 assert(!/[−–-]\d/.test(screen.root.querySelector('[data-history]').text));
}

// R3-02: "Checked so far" shows the last four answers; a line with missing parts older than that stays one button away, and a miss a narrowed walk left out of `order` is reachable too.
{
 const initial=make();initial.copy={id:'copy'};
 for(let i=10;i<16;i++)initial.rows.push({token:'p:'+i,kind:'part',quantity:2,missing:i===10||i===99?1:0,name:'Part '+i,item_no:String(i),color_name:'Red'});
 initial.rows.push({token:'p:99',kind:'part',quantity:2,missing:1,name:'Left out',item_no:'99',color_name:'Red'});
 initial.session.order=['p:10','p:11','p:12','p:13','p:14','p:15'];initial.session.cursor=6;initial.session.misses=['p:99','p:10'];
 initial.session.answers={'p:99':'answered'};for(const t of initial.session.order)initial.session.answers[t]='answered';
 const screen=boot(initial,{endpoint:'/check/copy',imageUrl:'/images/0'});
 const history=screen.root.querySelector('[data-history]');
 assert(history.text.includes('Show all 7 checked lines · 2 more with missing parts'));
 assert.equal(history.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='set_count').length,0,'none of the last four has a missing count');
 screen.root.handlers.click({target:history.querySelectorAll('[data-action]').find(b=>b.dataset.action==='show_found')});
 const all=screen.root.querySelector('[data-history]');
 assert.equal(all.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='set_count').length,4,'both missing lines, the one left out of the walk too, have a stepper');
}
// #222: a missing-only run counts the parts it walks. #214: Check on skipped parts walks them in the part view.
{
  const run=make();run.session.scope='missing';run.session.order=['p:1'];run.session.answers={'p:2':'answered'};
  assert.deepEqual(plain(progress(run)),{found:0,missing:0,skipped:0,remaining:1});
  const skipped=make();skipped.session.answers={'p:1':'skipped','p:2':'answered','m:1':'skipped'};skipped.session.cursor=3;
  apply(skipped,{action:'recheck'});
  assert.deepEqual(plain(skipped.session.order),['p:1','m:1']);assert.equal(skipped.session.cursor,0);assert.equal(skipped.session.scope,'skipped');
  assert.equal(skipped.session.answers['p:2'],'answered');
  apply(skipped,{action:'recheck',tokens:['m:1']});assert.deepEqual(plain(skipped.session.order),['m:1']);
}

// #214 / #222: the end of a check shows three steps, starts at step 2 with nothing skipped; a missing-only run is headed and counted on its own.
(async()=>{
 const ended=()=>{const s=make();s.copy={id:'copy',completeness_source:'derived'};s.session.cursor=3;s.session.spares='no';s.session.answers={'p:1':'skipped','p:2':'answered','m:1':'skipped'};
  s.rows.forEach(r=>{r.name='Part';r.item_no=r.token;r.color_name='Red';r.image=null;});s.rows[1].missing=1;s.session.misses=['p:2'];return s;};
 let screen=boot(ended(),{endpoint:'/check/copy',imageUrl:'/images/0'});
 assert(screen.stage.text.includes('Skipped · 2 entries not checked yet'));
 assert(screen.stage.text.includes('Check the 2 skipped parts'));assert(screen.stage.text.includes('Leave them unchecked'));
 assert(screen.stage.text.includes('Missing so far · 1 entry'));
 assert(screen.stage.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='check_one').length===2);
 screen.click('leave_skipped');
 assert(screen.stage.text.includes('Done · 1 still missing'));assert(!screen.stage.text.includes('Check the 2 skipped parts'));
 assert(screen.stage.querySelectorAll('LI').length===3,'Step 2 shows the 1/2/3 header');assert.equal(screen.stage.children[0].tagName,'OL');
 screen.click('finish_view');assert(screen.stage.text.includes('Finish'));
 // Check on one skipped part walks only that part in the part view.
 screen=boot(ended(),{endpoint:'/check/copy',imageUrl:'/images/0'});
 const one=screen.stage.querySelectorAll('[data-action]').find(b=>b.dataset.action==='check_one'&&b.dataset.token==='m:1');
 screen.root.handlers.click({target:one});await screen.settle();
 assert.equal(screen.sent[0].payload.action,'recheck');assert.deepEqual(screen.sent[0].payload.tokens,['m:1']);
 assert.deepEqual(JSON.parse(JSON.stringify(screen.server().session.order)),['m:1']);assert(screen.stage.text.includes('Figure review'));
 // Nothing skipped: the screen starts at the missing step.
 const none=ended();none.session.answers={'p:1':'answered','p:2':'answered','m:1':'answered'};
 screen=boot(none,{endpoint:'/check/copy',imageUrl:'/images/0'});
 assert(!screen.stage.text.includes('not checked yet'));assert(screen.stage.text.includes('Done · 1 still missing'));
 // A missing-only run: heading with the tag, the part's missing count, its own legend.
 const run=ended();run.session.scope='missing';run.session.order=['p:2'];run.session.cursor=0;run.session.answers={'p:1':'answered'};run.rows[1].quantity=3;
 screen=boot(run,{endpoint:'/check/copy',imageUrl:'/images/0'});
 assert(screen.stage.text.includes('Missing part line 1 of 1'));assert(screen.stage.text.includes('Missing only'));
 assert(screen.stage.text.includes('Missing since the last check: 1 of 3'));assert(screen.stage.text.includes('Found ×3'));
 assert.equal(screen.root.querySelector('[data-legend]').children.map(n=>n.textContent).join(' · '),'0 lines found · 0 missing · 1 to check · missing parts only');
 console.log('Brick Work checker end steps and missing-only run passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// #1575: the damaged control on a part line: closed by default, D opens it, "+" posts set_damaged, the found button counts it, Undo takes it back; a figure line has none.
(async()=>{
 const initial=make();initial.copy={id:'copy',completeness_source:'derived'};
 initial.rows.forEach(r=>{r.name='Part';r.item_no=r.token;r.color_name='Red';});
 assert.deepEqual(plain(keyCommand('d',false,true,4)),{action:'toggle_damaged'});assert.equal(keyCommand('d',false,true,null),null);assert.equal(keyCommand('d',true,true,4),null);
 const clamped=make();apply(clamped,{action:'set_damaged',token:'p:1',damaged:9});assert.equal(clamped.rows[0].damaged,4);
 clamped.session.sections={'p:2@a':{q:3,missing:1,damaged:0}};apply(clamped,{action:'set_damaged',token:'p:2@a',damaged:5});assert.equal(clamped.session.sections['p:2@a'].damaged,2);
 let screen=boot(initial,{endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'});
 const actions=name=>screen.stage.querySelectorAll('[data-action]').filter(b=>b.dataset.action===name);
 assert.equal(actions('toggle_damaged').length,1);assert(!screen.stage.text.includes('Damaged pieces are there'),'closed by default');
 screen.key('d');assert(screen.stage.text.includes('Damaged pieces are there, so they count as found.'));assert(screen.stage.text.includes('of 4'));
 assert.deepEqual(actions('set_damaged').map(b=>b.disabled),[true,false]);   // − stops at 0
 screen.click('set_damaged');
 assert(screen.stage.text.includes('Found ×4 · 1 damaged'));
 const posted=screen.sent[0].payload;assert.deepEqual([posted.action,posted.token,posted.damaged],['set_damaged','p:1',1]);
 await screen.settle();
 screen.click('undo');assert(!screen.stage.text.includes('· 1 damaged'));assert(screen.stage.text.includes('Found ×4'));
 await screen.settle();
 const lined=make();lined.copy={id:'copy',completeness_source:'derived'};lined.session.cursor=2;lined.rows.forEach(r=>{r.name='Part';r.item_no=r.token;r.color_name='Red';});
 screen=boot(lined,{endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'});
 assert(screen.stage.text.includes('Figure review'));assert.equal(screen.stage.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='toggle_damaged').length,0);
 screen.key('d');assert.equal(screen.sent.length,0);assert(!screen.stage.text.includes('Damaged pieces are there'));
 console.log('Brick Work damaged control passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// Review of a part outside a narrowed walk joins the walk; a missing-only run stays one after a skipped walk and counts its own members.
{
  const s=make();s.session.order=['p:1'];s.session.cursor=1;s.session.answers={'p:1':'answered'};
  apply(s,{action:'select',token:'m:1'});assert.deepEqual(plain(s.session.order),['p:1','m:1']);assert.equal(s.session.cursor,1);
  const run=make();run.session.scope='missing';run.session.members=['p:1','p:2'];run.session.order=['p:1','p:2'];run.session.answers={'p:1':'answered','p:2':'skipped'};
  apply(run,{action:'recheck'});assert.equal(run.session.scope,'missing');assert.deepEqual(plain(run.session.order),['p:2']);
  assert.deepEqual(plain(progress(run)),{found:1,missing:0,skipped:1,remaining:0});
}

// #1463 / #1601: section-step apply() updates section and line deltas, and step UI state tracks the step token.
(async()=>{
  const sectioned=()=>({
    copy:{id:'copy',completeness_source:'derived'},
    rows:[{token:'p:X',kind:'part',quantity:4,missing:0,name:'Brick',item_no:'3001',color_name:'Red'}],
    session:{id:'sec-session',sort:'section',model:1,order:['p:X@main','p:X@1'],cursor:0,answers:{},misses:[],undo:[],spares:null,
      sections:{'p:X@main':{q:2,missing:0,damaged:0},'p:X@1':{q:2,missing:0,damaged:0}}}
  });
  const s=sectioned();
  apply(s,{action:'answer',token:'p:X@1',found:1});
  assert.equal(s.session.sections['p:X@1'].missing,1);
  assert.equal(s.rows[0].missing,1);
  assert.equal(s.session.answers['p:X@1'],'answered');
  assert.equal(s.session.answers['p:X'],undefined);
  assert.deepEqual(plain(s.session.misses),['p:X@1']);   // Missing so far holds step tokens, as the server keeps them
  apply(s,{action:'found_one',token:'p:X@1'});
  assert.equal(s.session.sections['p:X@1'].missing,0);
  assert.equal(s.rows[0].missing,0);
  assert.deepEqual(plain(s.session.misses),[]);
  apply(s,{action:'skip',token:'p:X@main'});
  assert.equal(s.session.answers['p:X@main'],'skipped');
  const screen=boot(sectioned(),{endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'});
  assert(screen.stage.text.includes('Found ×2'));
  screen.key('d');assert(screen.stage.text.includes('Damaged pieces are there'));
  screen.click('answer');await screen.settle();
  assert.equal(screen.sent[0].payload.token,'p:X@main');
  assert(!screen.stage.text.includes('Damaged pieces are there'));
  assert(screen.stage.text.includes('Found ×2'));
  screen.click('decrease');screen.click('answer');await screen.settle();
  assert.deepEqual([screen.sent[1].payload.token,screen.sent[1].payload.found],['p:X@1',1]);
  screen.click('back');await screen.settle();
  assert(screen.stage.text.includes('Recorded · 1 missing'));
  // #1700: a by-section missing-only step counts the section's missing pieces, not the part line's.
  const run=sectioned();run.rows[0].quantity=6;run.rows[0].missing=1;Object.assign(run.session,{scope:'missing',members:['p:X@1'],order:['p:X@1'],spares:'no'});run.session.sections['p:X@1']={q:1,missing:1,damaged:0};
  assert(boot(run,{endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'}).stage.text.includes('Missing since the last check: 1 of 1'));
  console.log('Brick Work by-section apply and step card passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// #1651: in a by-section session recheck walks skipped section steps instead of line tokens.
{
  const makeRecheck=()=>({
    copy:{id:'copy',completeness_source:'derived'},
    rows:[{token:'p:1',kind:'part',quantity:3,missing:0,name:'Brick',item_no:'3001',color_name:'Red'}],
    session:{id:'sec-recheck',sort:'section',model:1,order:['p:1@a','p:1@b'],cursor:2,answers:{'p:1@a':'skipped','p:1@b':'answered'},misses:[],undo:[],spares:null,
      sections:{'p:1@a':{q:2,missing:0,damaged:0},'p:1@b':{q:1,missing:0,damaged:0}}}
  });
  const state=makeRecheck();
  apply(state,{action:'recheck',token:null});
  assert.deepEqual(plain(state.session.order),['p:1@a']);
  assert.equal(state.session.cursor,0);
  assert.equal(state.session.scope,'skipped');
  const reordered=makeRecheck();
  reordered.session.order=['p:1@b','p:1@a'];
  reordered.session.answers={'p:1@a':'skipped','p:1@b':'skipped'};
  apply(reordered,{action:'recheck',token:null});
  assert.deepEqual(plain(reordered.session.order),['p:1@b','p:1@a']);
  const named=makeRecheck();
  named.session.answers={'p:1@a':'skipped','p:1@b':'skipped'};
  apply(named,{action:'recheck',token:null,tokens:['p:1@b']});
  assert.deepEqual(plain(named.session.order),['p:1@b']);
  assert.equal(named.session.cursor,0);
  assert.equal(named.session.scope,'skipped');
  console.log('Brick Work by-section recheck passed');
}

// #1463: what a by-section step shows: heading, section need, the "asked there" line, the "Not in the model" group and the finished list.
(async()=>{
  const fixture=(order,sections,labels,extra={})=>({
    copy:{id:'copy',completeness_source:'derived'},
    rows:[{token:'p:X',kind:'part',quantity:4,missing:0,name:'Brick',item_no:'3001',color_name:'Red'}],
    session:{id:'sec-ui',sort:'section',model:1,order,cursor:0,answers:{},misses:[],undo:[],spares:null,sections,section_labels:labels,...extra}
  });
  const opts={endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'};
  const squash=t=>t.replace(/\s+/g,' ');
  let screen=boot(fixture(['p:X@main','p:X@1'],{'p:X@main':{q:2,missing:0,damaged:0},'p:X@1':{q:2,missing:0,damaged:0}},{'p:X@main':'Castle','p:X@1':'Tower'}),opts);
  let text=squash(screen.stage.text);
  assert(text.includes('Castle · step 1 of 2'));assert(/Need 2\b/.test(text));
  assert(text.includes('2 in Castle · 2 more in Tower, asked there'));
  assert(!text.includes('Part line'));
  assert(!text.includes('These lines are in the inventory'));
  // the labels stay when a server result carries a session without them
  const kept=merge(plain(fixture(['p:X@n'],{'p:X@n':{q:1,missing:0}},{'p:X@n':'Not in the model'})),{partial:true,session:{id:'sec-ui',order:['p:X@n']},rows:[]});
  assert.equal(kept.session.section_labels['p:X@n'],'Not in the model');
  screen=boot(fixture(['p:X@n'],{'p:X@n':{q:1,missing:0,damaged:0}},{'p:X@n':'Not in the model'}),opts);
  text=squash(screen.stage.text);
  assert(text.includes('These lines are in the inventory, but not in the 3D model. They are checked before the minifigures, so nothing in the inventory is left out.'));
  assert(text.includes('Not in the model · step 1 of 1'));
  assert(text.includes('In the inventory, but the 3D model does not use it.'));
  assert(!text.includes('asked there'));
  // the finished view: one row per section with missing parts, and the sentence for a line missing in two sections
  const done=fixture(['p:X@main','p:X@1'],{'p:X@main':{q:4,missing:1,damaged:0},'p:X@1':{q:2,missing:1,damaged:0}},{'p:X@main':'Castle','p:X@1':'Drawbridge'},{cursor:2,spares:'no',misses:['p:X@main','p:X@1'],answers:{'p:X@main':'answered','p:X@1':'answered'}});
  done.rows[0].quantity=6;done.rows[0].missing=2;
  screen=boot(done,opts);
  screen.click('finish_view');
  text=squash(screen.stage.text);
  assert(text.includes('Missing · one row per section'));assert(!text.includes('Missing so far'));
  assert(text.includes('Castle'));assert(text.includes('1 of 4 missing'));assert(text.includes('Drawbridge'));assert(text.includes('1 of 2 missing'));
  assert(text.includes('Brick is missing once in Castle and once in Drawbridge: the set misses 2 of its 6. The result is the same as a check in Inventory order.'));
  // an undo of the start returns no session: the labels must not make an empty object of it
  assert.equal(merge(plain(fixture(['p:X@main'],{'p:X@main':{q:2,missing:0}},{'p:X@main':'Castle'})),{partial:true,session:null,rows:[]}).session,null);
  // the progress counts steps: one answered section of two leaves one to check
  const half=fixture(['p:X@main','p:X@1'],{'p:X@main':{q:2,missing:0,damaged:0},'p:X@1':{q:2,missing:0,damaged:0}},{'p:X@main':'Castle','p:X@1':'Tower'},{cursor:1,answers:{'p:X@main':'answered'}});
  assert.deepEqual(plain(progress(half)),{found:1,missing:0,skipped:0,remaining:1});
  console.log('Brick Work by-section step card and finished list passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// #1575 slice 4 (frame 156): the damaged control in a missing-only run, by line and by section: "Some are damaged", D opens it, "+" posts set_damaged, Undo takes it back, a lower found lowers damaged.
(async()=>{
  const opts={endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'};
  const actions=(screen,name)=>screen.stage.querySelectorAll('[data-action]').filter(b=>b.dataset.action===name);
  const run=make();run.copy={id:'copy',completeness_source:'derived'};run.rows.forEach(r=>{r.name='Part';r.item_no=r.token;r.color_name='Red';});
  run.rows[1].quantity=3;run.rows[1].missing=1;run.session.scope='missing';run.session.members=['p:2'];run.session.order=['p:2'];run.session.answers={'p:1':'answered'};run.session.spares='no';
  let screen=boot(run,opts);
  assert(screen.stage.text.includes('Missing only'));assert.equal(actions(screen,'toggle_damaged').length,1);assert(!screen.stage.text.includes('Damaged pieces are there'),'closed by default');
  screen.key('d');assert(screen.stage.text.includes('Damaged pieces are there, so they count as found.'));assert(screen.stage.text.includes('of 2'));
  screen.click('set_damaged');
  assert.deepEqual(plain([screen.sent[0].payload.action,screen.sent[0].payload.token,screen.sent[0].payload.damaged]),['set_damaged','p:2',1]);
  assert(screen.stage.text.includes('Found ×3 · 1 damaged'));
  screen.click('undo');assert(!screen.stage.text.includes('· 1 damaged'));assert(screen.stage.text.includes('Found ×3'));   // before the save lands: the stub server returns no rows
  await screen.settle();assert.deepEqual(screen.sent.map(x=>x.payload.action),['set_damaged','undo']);
  // damaged 2 of 2 found, then an answer of 1 found lowers it to 1, on the screen and on the server
  const more=()=>actions(screen,'set_damaged').find(b=>b.dataset.delta==='1');
  screen.root.handlers.click({target:more()});screen.root.handlers.click({target:more()});
  assert(screen.stage.text.includes('Found ×3 · 2 damaged'));assert(more().disabled,'+ stops at the pieces found');
  await screen.settle();assert.equal(screen.server().rows[1].damaged,2);
  screen.key('d');screen.key('1');screen.click('answer');await screen.settle();   // #1627: while Damaged is open 1 to 9 count damaged pieces, so D closes it first
  assert.deepEqual(plain([screen.sent.at(-1).payload.action,screen.sent.at(-1).payload.found]),['answer',1]);assert.equal(screen.server().rows[1].damaged,1);
  // by section: the step is the section token, bounded by that section's found
  const sec={copy:{id:'copy',completeness_source:'derived'},rows:[{token:'p:X',kind:'part',quantity:4,missing:1,name:'Brick',item_no:'3001',color_name:'Red'}],
    session:{id:'sec-missing',sort:'section',model:1,scope:'missing',members:['p:X@1'],order:['p:X@1'],cursor:0,answers:{'p:X@main':'answered'},misses:[],undo:[],spares:'no',
      sections:{'p:X@main':{q:2,missing:0,damaged:0},'p:X@1':{q:2,missing:1,damaged:0}},section_labels:{'p:X@main':'Castle','p:X@1':'Tower'}}};
  screen=boot(sec,opts);
  assert(screen.stage.text.includes('Tower · step 1 of 1'));assert(screen.stage.text.includes('Missing only'));assert.equal(actions(screen,'toggle_damaged').length,1);
  screen.key('d');assert(screen.stage.text.includes('of 1'));
  screen.click('set_damaged');
  assert.deepEqual(plain([screen.sent[0].payload.action,screen.sent[0].payload.token,screen.sent[0].payload.damaged]),['set_damaged','p:X@1',1]);
  assert(screen.stage.text.includes('Found ×2 · 1 damaged'));
  await screen.settle();assert.equal(screen.server().session.sections['p:X@1'].damaged,1);assert.equal(screen.server().session.sections['p:X@main'].damaged,0);
  screen.click('undo');assert(!screen.stage.text.includes('· 1 damaged'));
  await screen.settle();
  console.log('Brick Work damaged control in the missing-only run passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// #1682: in a missing-only session with need/gap maps, Need and Found count the missing pieces; scope all keeps whole-line counts.
{
  const missingState=()=>({
    rows:[{token:'p:1',kind:'part',quantity:4,missing:1}],
    session:{id:'m1',scope:'missing',need:{'p:1':1},gap:{'p:1':1},order:['p:1'],cursor:0,answers:{},misses:[],undo:[],spares:'no',sort:'inventory'}
  });
  const s1=missingState();
  assert.equal(stepNeed(s1,s1.rows[0],'p:1'),1);
  apply(s1,{action:'answer',token:'p:1',found:1});
  assert.equal(s1.rows[0].missing,0);assert.equal(s1.session.gap['p:1'],0);
  apply(s1,{action:'answer',token:'p:1',found:0});
  assert.equal(s1.rows[0].missing,1);assert.equal(s1.session.gap['p:1'],1);
  const s0=missingState();
  apply(s0,{action:'answer',token:'p:1',found:0});
  assert.equal(s0.rows[0].missing,1);assert.equal(s0.session.gap['p:1'],1);
  const s2=missingState();
  apply(s2,{action:'answer',token:'p:1',found:1});apply(s2,{action:'answer',token:'p:1',found:1});
  assert.equal(s2.rows[0].missing,0);assert.equal(s2.session.gap['p:1'],0);
  const s3=missingState();s3.rows[0].missing=3;
  apply(s3,{action:'answer',token:'p:1',found:1});
  assert.equal(s3.rows[0].missing,2);assert.equal(s3.session.gap['p:1'],0);
  assert.equal(missGap(s1,'p:1'),1);
  const figState={
    rows:[{token:'m:1',kind:'figure',quantity:2,missing:1}],
    session:{id:'mf1',scope:'missing',need:{'m:1':1},gap:{'m:1':1},order:['m:1'],cursor:0,answers:{},misses:['m:1'],undo:[],spares:'no',sort:'inventory'}
  };
  apply(figState,{action:'found_one',token:'m:1'});
  assert.equal(figState.rows[0].missing,0);assert.equal(figState.session.gap['m:1'],0);
  assert.deepEqual(plain(figState.session.misses),[]);
  const allState={rows:[{token:'p:1',kind:'part',quantity:4,missing:1}],session:{id:'a1',scope:'all',order:['p:1'],cursor:0,answers:{},misses:[],undo:[],spares:null,sort:'inventory'}};
  assert.equal(stepNeed(allState,allState.rows[0],'p:1'),4);
  assert.equal(missGap(allState,'p:1'),null);
}
// #1686: in a missing-only session, selecting a plain line outside the walk records its need and gap at once, as the server does.
{
  const state={
    rows:[{token:'p:1',kind:'part',quantity:4,missing:1},{token:'p:2',kind:'part',quantity:4,missing:3}],
    session:{id:'sel1',scope:'missing',need:{'p:1':1},gap:{'p:1':1},order:['p:1'],cursor:0,answers:{},misses:[],undo:[],spares:'no',sort:'inventory'}
  };
  apply(state,{action:'select',token:'p:2'});
  assert.equal(state.session.need['p:2'],3);assert.equal(state.session.gap['p:2'],3);
  // an answer sent before the save returns counts within need 3
  apply(state,{action:'answer',token:'p:2',found:3});
  assert.equal(state.rows[1].missing,0);assert.equal(state.session.gap['p:2'],0);
}
(async()=>{
  const missingState=()=>({
    copy:{id:'copy',completeness_source:'derived'},
    rows:[{token:'p:1',kind:'part',quantity:4,missing:1,name:'Plate',item_no:'3020',color_name:'Tan'}],
    session:{id:'m1',scope:'missing',need:{'p:1':1},gap:{'p:1':1},order:['p:1'],cursor:0,answers:{},misses:[],undo:[],spares:'no',sort:'inventory'}
  });
  const opts={endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'};
  const screen=boot(missingState(),opts);
  assert(screen.stage.text.includes('Found ×1'),'#1688: a missing-only step starts at Need');
  assert.equal(screen.stage.children[0].children[0].children[2].children[0].children[1].textContent,'1');
  screen.click('increase');
  assert(screen.stage.text.includes('Found ×1'));
  screen.click('answer');await screen.settle();
  assert.equal(screen.sent[0].payload.found,1);
  assert.equal(screen.server().rows[0].missing,0);
  // Checked-so-far card and set_count also count within need.
  const listed=missingState();listed.session.answers={'p:1':'answered'};listed.session.misses=['p:1'];listed.session.cursor=1;
  const histScreen=boot(listed,opts);
  const history=histScreen.root.querySelector('[data-history]');
  assert(history.text.includes('need 1'));
  assert(history.text.includes('1 missing'));
  const steps=()=>history.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='set_count');
  assert.deepEqual(steps().map(b=>b.disabled),[true,false]);
  assert.equal(history.querySelectorAll('SPAN').find(n=>n.className==='chk-found-n').text.replace(/\s+/g,' ').trim(),'0 found');
  histScreen.root.handlers.click({target:steps()[1]});await histScreen.settle();
  assert.equal(histScreen.sent[0].payload.found,1);
  assert.equal(histScreen.server().rows[0].missing,0);
  // Found 1 then an external rise in row missing: card shows 1 found from stored gap and "less" raises missing by 1.
  const drifted=missingState();
  apply(drifted,{action:'found_one',token:'p:1'});
  assert.equal(drifted.rows[0].missing,0);assert.equal(drifted.session.gap['p:1'],0);
  drifted.rows[0].missing=2;
  const driftedScreen=boot(drifted,opts);
  const driftedHistory=driftedScreen.root.querySelector('[data-history]');
  const driftedSteps=()=>driftedHistory.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='set_count');
  assert.equal(driftedHistory.querySelectorAll('SPAN').find(n=>n.className==='chk-found-n').text.replace(/\s+/g,' ').trim(),'1 found');
  assert.deepEqual(driftedSteps().map(b=>b.disabled),[false,true]);
  driftedScreen.root.handlers.click({target:driftedSteps()[0]});await driftedScreen.settle();
  assert.equal(driftedScreen.sent[0].payload.found,0);
  assert.equal(driftedScreen.server().rows[0].missing,3);
  assert.equal(driftedScreen.server().session.gap['p:1'],1);
  assert.equal(driftedHistory.querySelectorAll('SPAN').find(n=>n.className==='chk-found-n').text.replace(/\s+/g,' ').trim(),'0 found');
  // Unknown quantity in missing-only mode still steps within known need.
  const unknown={
    copy:{id:'copy',completeness_source:'derived'},
    rows:[{token:'p:1',kind:'part',quantity:null,missing:1,name:'Plate',item_no:'3020',color_name:'Tan'}],
    session:{id:'m2',scope:'missing',need:{'p:1':1},gap:{'p:1':1},order:['p:1'],cursor:1,answers:{'p:1':'answered'},misses:['p:1'],undo:[],spares:'no',sort:'inventory'}
  };
  const unkScreen=boot(unknown,opts);
  const unkHistory=unkScreen.root.querySelector('[data-history]');
  const unkMore=unkHistory.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='set_count')[1];
  assert.equal(unkMore.disabled,false);
  unkScreen.root.handlers.click({target:unkMore});await unkScreen.settle();
  assert.equal(unkScreen.sent.length,1);
  assert.equal(unkScreen.sent[0].payload.action,'set_count');
  assert.equal(unkScreen.sent[0].payload.found,1);
  assert.equal(unkScreen.server().rows[0].missing,0);
  assert.equal(unkScreen.server().session.gap['p:1'],0);
  // Selecting a line outside a missing-only walk uses the need/gap returned by the server.
  const outside={
    copy:{id:'copy',completeness_source:'derived'},
    rows:[
      {token:'p:1',kind:'part',quantity:4,missing:1,name:'Plate',item_no:'3020',color_name:'Tan'},
      {token:'p:2',kind:'part',quantity:4,missing:1,name:'Brick',item_no:'3001',color_name:'Red'}
    ],
    session:{id:'m-sel',scope:'missing',members:['p:1'],need:{'p:1':1},gap:{'p:1':1},order:['p:1'],cursor:0,answers:{},misses:[],undo:[],spares:'no',sort:'inventory'}
  };
  const selScreen=boot(outside,opts,(srv,p)=>{if(p.action==='select'&&p.token==='p:2'){srv.session.need['p:2']=1;srv.session.gap['p:2']=1;}});
  const selBtn=new Element('button');selBtn.dataset={action:'select',token:'p:2'};
  selScreen.root.handlers.click({target:selBtn});await selScreen.settle();
  assert.equal(selScreen.stage.children[0].children[0].children[2].children[0].children[1].textContent,'1');
  assert(selScreen.stage.text.includes('Found ×1'));
  selScreen.click('increase');
  assert(selScreen.stage.text.includes('Found ×1'));
  selScreen.click('answer');await selScreen.settle();
  assert.equal(selScreen.sent[1].payload.found,1);
  assert.equal(selScreen.server().rows[1].missing,0);
  assert.equal(selScreen.server().session.gap['p:2'],0);
  // #1686: Clamp: missing cannot exceed quantity; gap stores the requested change.
  const clampedMiss={
    rows:[{token:'p:1',kind:'part',quantity:4,missing:4}],
    session:{id:'mc',scope:'missing',need:{'p:1':1},gap:{'p:1':0},order:['p:1'],cursor:1,answers:{'p:1':'answered'},misses:['p:1'],undo:[],spares:'no',sort:'inventory'}
  };
  apply(clampedMiss,{action:'set_count',token:'p:1',found:0});
  assert.equal(clampedMiss.rows[0].missing,4);assert.equal(clampedMiss.session.gap['p:1'],1);
  const partialClamp={
    rows:[{token:'p:1',kind:'part',quantity:4,missing:3}],
    session:{id:'mc2',scope:'missing',need:{'p:1':2},gap:{'p:1':0},order:['p:1'],cursor:1,answers:{'p:1':'answered'},misses:['p:1'],undo:[],spares:'no',sort:'inventory'}
  };
  apply(partialClamp,{action:'set_count',token:'p:1',found:0});
  assert.equal(partialClamp.rows[0].missing,4);assert.equal(partialClamp.session.gap['p:1'],2);
  const clampState={
    copy:{id:'copy',completeness_source:'derived'},
    rows:[{token:'p:1',kind:'part',quantity:4,missing:4,name:'Plate',item_no:'3020',color_name:'Tan'}],
    session:{id:'mc-ui',scope:'missing',need:{'p:1':1},gap:{'p:1':0},order:['p:1'],cursor:1,answers:{'p:1':'answered'},misses:['p:1'],undo:[],spares:'no',sort:'inventory'}
  };
  const clampScreen=boot(clampState,opts);
  const clampLess=clampScreen.root.querySelector('[data-history]').querySelectorAll('[data-action]').filter(b=>b.dataset.action==='set_count')[0];
  assert.equal(clampLess.disabled,false);
  clampScreen.root.handlers.click({target:clampLess});await clampScreen.settle();
  assert.equal(clampScreen.sent[0].payload.found,0);
  assert.equal(clampScreen.server().rows[0].missing,4);
  assert.equal(clampScreen.server().session.gap['p:1'],1);
  // Found 1 button uses stored gap in missing-only mode, including unknown-quantity lines.
  for(const [quantity,missing,gap,disabled] of [[4,2,0,true],[4,0,1,false],[null,1,0,true],[null,1,1,false]]){
    const s={
      copy:{id:'copy',completeness_source:'derived'},
      rows:[{token:'p:1',kind:'part',quantity,missing,name:'Plate',item_no:'3020',color_name:'Tan'}],
      session:{id:'mf-btn',scope:'missing',need:{'p:1':1},gap:{'p:1':gap},order:['p:1'],cursor:1,answers:{'p:1':'answered'},misses:['p:1'],undo:[],spares:'no',sort:'inventory'}
    };
    const btnScreen=boot(s,opts);
    const f1=btnScreen.stage.querySelectorAll('[data-action]').find(b=>b.dataset.action==='found_one');
    assert(f1,'Found 1 button rendered');
    assert.equal(f1.disabled,disabled);
  }
  // Unknown-quantity card in missing-only mode shows Need and Found while keeping the damaged control hidden.
  const unkCard={
    copy:{id:'copy',completeness_source:'derived'},
    rows:[{token:'p:1',kind:'part',quantity:null,missing:1,name:'Plate',item_no:'3020',color_name:'Tan'}],
    session:{id:'m-unk-card',scope:'missing',need:{'p:1':1},gap:{'p:1':1},order:['p:1'],cursor:0,answers:{},misses:[],undo:[],spares:'no',sort:'inventory'}
  };
  const unkCardScreen=boot(unkCard,opts);
  assert.equal(unkCardScreen.stage.children[0].children[0].children[2].children[0].children[1].textContent,'1');
  assert(unkCardScreen.stage.text.includes('Found ×1'));
  assert.equal(unkCardScreen.stage.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='toggle_damaged').length,0);
  unkCardScreen.key('d');
  assert(!unkCardScreen.stage.text.includes('Damaged pieces are there'));
  console.log('Brick Work missing-only need and found stepper passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// #1782: the line that says what a checked set still lacks.
{
  const {gapLine}=context.window.BrickChecker;
  for(const [parts,damaged,figures,text] of [
    [0,0,0,''],[1,0,0,'1 part missing'],[2,0,0,'2 parts missing'],[0,1,0,'1 part damaged'],[0,2,0,'2 parts damaged'],
    [2,1,0,'2 parts missing, 1 damaged'],[2,0,1,'2 parts and 1 minifigure missing'],[0,0,1,'1 minifigure missing'],
    [0,0,2,'2 minifigures missing'],[2,0,2,'2 parts and 2 minifigures missing']
  ])assert.equal(gapLine({parts,damaged,figures}),text);
  for(const [parts,damaged,figures,text] of [[0,1,1,'1 part damaged and 1 minifigure missing'],[0,2,2,'2 parts damaged and 2 minifigures missing'],
    [2,1,1,'2 parts missing, 1 damaged and 1 minifigure missing'],[1,2,2,'1 part missing, 2 damaged and 2 minifigures missing']])assert.equal(gapLine({parts,damaged,figures}),text);
}

// #1795: Undo only with something to undo, the line after Start over, and the resume count with the answers still on the device.
(async()=>{
  const {undoSteps,entriesDone}=context.window.BrickChecker;
  const opts={endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'};
  const fresh=(extra={})=>{const s=make();s.copy={id:'copy',completeness_source:'derived'};Object.assign(s.session,{undo:[1]},extra);return s;};
  const undos=screen=>screen.stage.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='undo').length;
  assert.equal(undoSteps(null),0);assert.equal(undoSteps({undo:[1]}),0);assert.equal(undoSteps({undo:[1,2]}),1);
  assert.equal(undoSteps({undo:[1],replaced:'finished'}),1);
  assert.equal(undoSteps({undo:[1]},[{action:'answer'}]),1);assert.equal(undoSteps({undo:[1]},[{action:'answer'},{action:'undo'}]),0);
  let screen=boot(fresh(),opts);
  const note=()=>screen.root.querySelector('[data-restart-note]');
  assert.equal(undos(screen),0);assert.equal(note().hidden,true);
  screen.key('z');await screen.settle();assert.equal(screen.sent.length,0,'Z does not take back the start of a new check');
  screen.click('answer');assert.equal(undos(screen),1,'an answer still on its way can be undone');await screen.settle();
  // after Start over: the line and Undo; the first answer takes the line away
  screen=boot(fresh({replaced:'running'}),opts);
  assert.equal(undos(screen),1);assert.equal(note().hidden,false);assert.equal(note().textContent,'Your earlier answers are kept. Undo brings them back.');
  screen.click('answer');assert.equal(note().hidden,true);assert.equal(note().textContent,'');await screen.settle();assert.equal(note().hidden,true);
  screen=boot(fresh({replaced:'running'}),opts);
  screen.click('undo');await screen.settle();assert.deepEqual(screen.sent.map(x=>x.payload.action),['undo']);
  // Undo of the start brings the earlier check back under its own id: nothing is sent for the old one meanwhile, and what follows is kept and sent for the earlier check
  let offline=false;
  screen=boot(fresh({replaced:'running'}),opts,(server,payload)=>{if(offline)throw Error('offline');if(payload.action==='undo')server.session.id='earlier';});
  screen.click('undo');screen.key('f');screen.key('z');await screen.settle();
  assert.deepEqual(screen.sent.map(x=>x.payload.action),['undo']);
  offline=true;screen.key('f');await screen.settle();
  assert.equal(screen.sent[1].payload.session,'earlier');
  assert.deepEqual(JSON.parse(screen.data.get('bw-checker:copy:earlier')).map(p=>p.session),['earlier']);assert.equal(screen.data.get('bw-checker:copy:session'),'[]');
  // the earlier check still had an unsent answer: it shows at once and is sent; a finished check comes back under its own id too
  const waiting={action:'answer',token:'p:1',found:4,operation:'waiting',session:'earlier'};let unsent=0;
  screen=boot(fresh({replaced:'finished'}),opts,(server,payload)=>{if(payload.operation==='waiting'){unsent++;throw Error('offline');}if(payload.action==='undo')server.session.id='earlier';},{'bw-checker:copy:earlier':JSON.stringify([waiting])});
  screen.click('undo');await screen.settle();
  assert.equal(unsent,1);assert.equal(JSON.parse(screen.data.get('bw-checker:copy:earlier:state')).session.answers['p:1'],'answered');
  assert.equal(JSON.parse(screen.data.get('bw-checker:copy:earlier')).length,1);
  // Undo of a first answer after Start over stays in the new check
  screen=boot(fresh({replaced:'running'}),opts);
  screen.click('answer');await screen.settle();screen.click('undo');await screen.settle();screen.click('answer');await screen.settle();
  assert.deepEqual(screen.sent.map(x=>x.payload.action),['answer','undo','answer']);
  // a reload with an unsent answer: the server page says 0, the device holds 1
  const server=fresh(),cached=fresh(),answer={action:'answer',token:'p:1',found:4,operation:'offline',session:'session'};
  apply(cached,answer);apply(cached,{action:'skip',token:'p:2'});
  assert.equal(entriesDone(server),'0 of 3 entries done');assert.equal(entriesDone(cached),'1 of 3 entries done');
  const key='bw-checker:copy:session',stored={[key]:JSON.stringify([answer]),[key+':state']:JSON.stringify(cached)};
  const done=()=>screen.root.querySelector('[data-entries-done]').textContent;
  screen=boot(server,{...opts,landing:'true'},()=>{throw Error('offline');},stored);
  assert.equal(done(),'1 of 3 entries done');await screen.settle();assert.equal(done(),'1 of 3 entries done');
  screen=boot(server,{...opts,landing:'true'});
  assert.equal(done(),'server count','without a queue the server count stays');
  console.log('Brick Work undo offer, restart line and resume count passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// #1627: while Damaged is open, 1 to 9 set the damaged count (at most the pieces found) and D or Escape closes it.
{
  const open=(found,now)=>({open:true,found,now});
  assert.deepEqual(plain(keyCommand('3',false,true,null,open(5,1))),{action:'set_damaged',delta:2});
  assert.deepEqual(plain(keyCommand('9',false,true,null,open(4,1))),{action:'set_damaged',delta:3});
  assert.deepEqual(plain(keyCommand('Escape',false,true,null,open(4,1))),{action:'toggle_damaged'});
  assert.deepEqual(plain(keyCommand('d',false,true,null,open(4,1))),{action:'toggle_damaged'});
  assert.notEqual(keyCommand('3',false,true,null,null)?.action,'set_damaged');
  assert.deepEqual(plain(keyCommand('3',false,true,4,null)),{count:3});
  assert.equal(keyCommand('3',false,false,null,open(5,1)),null);
}

// #1782: a finished set check says what is missing and where to go next; without a gap "Back to the set" is the main button.
(async()=>{
  const finish=async (missing,damaged=0,figures=0)=>{
    const initial=make();initial.copy={id:'copy',completeness_source:'derived'};
    initial.rows.forEach(r=>{r.name='Part';r.item_no=r.token;r.color_name='Red';});
    initial.rows[0].damaged=damaged;initial.rows.find(r=>r.kind==='figure').missing=figures;
    initial.rows[0].missing=missing;   // the spare line p:3 is missing too, and never counts
    Object.assign(initial.session,{cursor:3,spares:'no',misses:missing?['p:1']:[],answers:{'p:1':'answered','p:2':'answered','m:1':'answered'}});
    const screen=boot(initial,{endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved',orderUrl:'/order?copy=copy',copyUrl:'/set/copy'});
    screen.click('finish_view');screen.click('finish');await screen.settle();
    assert.equal(screen.sent.at(-1).payload.action,'finish');assert(screen.stage.text.includes('Check saved'));
    return screen.stage;
  };
  const links=stage=>stage.querySelectorAll('A').map(a=>[a.textContent,a.href,a.className]);
  const undo=stage=>stage.querySelectorAll('[data-action]').filter(b=>b.dataset.action==='undo').map(b=>b.textContent);
  let stage=await finish(1);
  assert.equal(stage.querySelectorAll('P').filter(p=>p.textContent==='1 part missing').length,1);
  assert.deepEqual(links(stage),[['Order missing parts','/order?copy=copy','button primary'],['Back to the set','/set/copy','button']]);
  assert.deepEqual(undo(stage),['Undo']);
  for(const [missing,damaged,figures,text] of [[0,1,0,'1 part damaged'],[0,0,1,'1 minifigure missing'],[1,1,1,'1 part missing, 1 damaged and 1 minifigure missing']]) {
    stage=await finish(missing,damaged,figures);
    assert.equal(stage.querySelectorAll('P').filter(p=>p.textContent===text).length,1,text);
    assert.equal(links(stage)[0][0],'Order missing parts');
  }
  stage=await finish(0);
  assert(!stage.text.includes('missing'));
  assert.deepEqual(links(stage),[['Back to the set','/set/copy','button primary']]);
  assert.deepEqual(undo(stage),['Undo']);
  console.log('Brick Work gap line, damaged keys and finish row passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

// #1786 / #1792: a failed save in plain words; "Saved on this device" only when the stored queue holds the answer.
(async()=>{
  const opts={endpoint:'/check/copy',imageUrl:'/images/0',unresolvedUrl:'/unresolved'},key='bw-checker:copy:session';
  const fresh=()=>{const s=make();s.copy={id:'copy',completeness_source:'derived'};s.rows.forEach(r=>{r.name='Part';r.item_no=r.token;r.color_name='Red';});return s;};
  const line=screen=>screen.root.querySelector('[data-save-status]'),retry=screen=>screen.root.querySelector('[data-retry]');
  const offline=()=>{throw new TypeError('Failed to fetch');};
  const page=status=>({ok:status<400,status,json:async()=>JSON.parse('<!doctype html><h1>Error</h1>')});
  const answerThree=async(onPayload,keeps)=>{const screen=boot(fresh(),opts,onPayload,{},keeps);screen.click('decrease');screen.click('answer');await screen.settle();return screen;};
  const stays=screen=>assert(screen.root.querySelector('[data-history]').text.includes('1 missing'),'the answer stays on the screen');
  const OFFLINE='No connection. Saved on this device; it is sent when you are back online.',FAULT='Something went wrong on the server. Saved on this device.';
  for(const [reply,text] of [[offline,OFFLINE],[()=>page(500),FAULT],[()=>page(200),FAULT],[()=>({ok:true,status:200,json:async()=>({})}),FAULT]]) {
    let failing=true;
    const screen=await answerThree(()=>failing?reply():undefined);
    const queued=JSON.parse(screen.data.get(key));
    assert.deepEqual(queued.map(p=>[p.action,p.token,p.found]),[['answer','p:1',3]]);
    assert.equal(line(screen).textContent,text);assert.equal(line(screen).className,'check-waiting');
    assert.equal(retry(screen).hidden,false);stays(screen);
    await screen.settle();assert.equal(screen.sent.length,1,'nothing is sent again without Retry');
    failing=false;retry(screen).onclick();await screen.settle();
    assert.deepEqual(screen.sent.map(x=>x.payload.operation),[queued[0].operation,queued[0].operation],'Retry sends the same answer');
    assert.equal(line(screen).textContent,'✓ Saved');assert.equal(retry(screen).hidden,true);assert.equal(screen.data.get(key),'[]');
  }
  // the device did not keep the queue: the page does not say it did
  for(const [reply,text] of [[offline,'No connection. It is not certain whether this was saved.'],[()=>page(500),'Something went wrong on the server. It is not certain whether this was saved.']]) {
    const screen=await answerThree(reply,k=>k!==key);
    assert.equal(screen.data.has(key),false);assert.equal(line(screen).textContent,text);assert.equal(retry(screen).hidden,false);stays(screen);
  }
  // the server's own words stay; a refusal without words gets the shared sentence
  let screen=await answerThree(()=>({ok:false,status:409,json:async()=>({error:'This check changed. Reload to continue.'})}));
  assert.equal(line(screen).textContent,'This check changed. Reload to continue.');
  screen=await answerThree(()=>page(400));
  assert.equal(line(screen).textContent,'The server did not accept this. Reload the page and try again.');
  // a lost reply to Undo
  for(const [reply,text] of [[offline,'No connection. It is not certain whether this was undone. Press Undo again.'],[()=>page(500),'Something went wrong on the server. It is not certain whether this was undone. Press Undo again.']]) {
    screen=await answerThree((server,payload)=>payload.action==='undo'?reply():undefined);
    assert.equal(line(screen).textContent,'✓ Saved');
    screen.click('undo');await screen.settle();assert.equal(line(screen).textContent,text);
    // pressed again it is the same Undo, never a second one
    screen.click('undo');await screen.settle();assert.equal(line(screen).textContent,text);
    const undos=screen.sent.filter(x=>x.payload.action==='undo').map(x=>x.payload.operation);
    assert.equal(undos.length,2);assert.equal(undos[0],undos[1]);assert.equal(JSON.parse(screen.data.get(key)).length,1);
    // the same after a reload: the page sends the kept Undo, and a press sends that one again
    const again=boot(fresh(),opts,reply,Object.fromEntries(screen.data));await again.settle();assert.equal(line(again).textContent,text);
    again.click('undo');await again.settle();
    assert.deepEqual(again.sent.map(x=>x.payload.operation),[undos[0],undos[0]]);assert.equal(JSON.parse(again.data.get(key)).length,1);
  }
  console.log('Brick Work failed save words passed');
  // #1822: lent pieces need no answer and count as done, once per line.
  {
    // 160 pieces found, 2 missing, 12 lent (a line lent completely is no row): 174 in total.
    const checked=make();checked.lent=12;
    checked.rows=[{token:'p:1',kind:'part',quantity:160,missing:0,checked:1},{token:'p:2',kind:'part',quantity:2,missing:2,checked:1}];
    Object.assign(checked.session,{order:['p:1','p:2'],cursor:2,answers:{'p:1':'answered','p:2':'answered'},misses:['p:2']});
    const sum=summary(checked);
    assert.equal(sum.total,174);assert.equal(sum.lent,12);
    // summary() counts `missing` in lines (1 here), and `pieces` holds every answered piece, the 2 missing and the 12 lent too: 160 + 2 + 12 = 174.
    assert.deepEqual(plain([sum.pieces,sum.found,sum.missing,sum.remaining]),[174,1,1,0]);
    const missingPieces=checked.rows.reduce((n,r)=>n+r.missing,0),foundPieces=checked.rows.reduce((n,r)=>n+r.quantity-r.missing,0);
    assert.deepEqual([foundPieces,missingPieces],[160,2]);assert.equal(foundPieces+missingPieces+sum.lent,sum.total);
    // a partly lent line: 7 pieces to check and 5 lent are 12; before the answer only the 5 lent are done
    const partly=make();partly.rows=[{token:'p:1',kind:'part',quantity:7,missing:0,lent:5}];partly.session.order=['p:1'];
    assert.deepEqual(plain([summary(partly).pieces,summary(partly).total,summary(partly).lent]),[5,12,5]);
    // the same line in two sections, 4 and 3 pieces: the 5 lent count once
    const sections=plain(partly);
    Object.assign(sections.session,{sort:'section',order:['p:1@a','p:1@b'],sections:{'p:1@a':{q:4,missing:0,damaged:0},'p:1@b':{q:3,missing:0,damaged:0}}});
    assert.deepEqual(plain([summary(sections).lines,summary(sections).pieces,summary(sections).total,summary(sections).lent]),[2,5,12,5]);
    // every line lent completely: nothing is left to check, and the check can finish
    const all=make();all.copy={id:'copy'};all.rows=[];all.lent=12;all.session.order=[];
    assert.deepEqual(plain(progress(all)),{found:0,missing:0,skipped:0,remaining:0});
    assert.deepEqual(plain([summary(all).pieces,summary(all).total,summary(all).lent]),[12,12,12]);
    apply(all,{action:'finish',checked:true});
    assert.equal(all.session.finished,true);assert.equal(all.copy.set_checked,true);
    assert.equal(progress(all).remaining,0);
  }
  // #1822: a missing-only walk leaves the lent pieces of its rows out, as it leaves out state.lent.
  {
    const walk=lent=>{const s=make();s.rows=[{token:'p:1',kind:'part',quantity:4,missing:1,...(lent?{lent}:{})}];Object.assign(s.session,{scope:'missing',members:['p:1'],order:['p:1']});return s;};
    const lentWalk=walk(3),plainWalk=walk(0);
    assert.deepEqual(plain(summary(lentWalk)),plain(summary(plainWalk)));
    assert.deepEqual(plain([summary(lentWalk).pieces,summary(lentWalk).total,summary(lentWalk).lent]),[0,4,null]);
    for(const s of [lentWalk,plainWalk])s.session.answers={'p:1':'answered'};
    assert.deepEqual(plain(summary(lentWalk)),plain(summary(plainWalk)));
    assert.deepEqual([summary(lentWalk).pieces,summary(lentWalk).total],[4,4]);
  }
  // #1822: a normal walk counts the lent pieces of a row: 160 found, 2 missing and 12 lent are 174.
  {
    const s=make();s.rows=[{token:'p:1',kind:'part',quantity:162,missing:2,lent:12}];
    Object.assign(s.session,{order:['p:1'],answers:{'p:1':'answered'},misses:['p:1']});
    const sum=summary(s),r=s.rows[0];
    assert.deepEqual([sum.pieces,sum.total,sum.lent],[174,174,12]);
    assert.equal((r.quantity-r.missing)+r.missing+sum.lent,sum.total);
  }
  // #1822: a row that comes back without `lent` keeps the one it has, and the counts stay.
  {
    const s=make();s.rows=[{token:'p:1',kind:'part',quantity:7,missing:0,lent:5},{token:'p:2',kind:'part',quantity:2,missing:0}];s.session.order=['p:1','p:2'];
    const before=plain(summary(s));
    for(const row of [{token:'p:1',missing:0},{token:'p:1',quantity:7,missing:0}]) {
      const after=merge(s,{partial:true,session:plain(s.session),rows:[row,{token:'p:2',quantity:2,missing:0}]});
      assert.equal(after.rows[0].lent,5);assert.equal(Object.hasOwn(after.rows[1],'lent'),false);
      assert.deepEqual(plain(summary(after)),before);
    }
  }
  // #1822: lent pieces that came back are in the row's quantity again, so they do not count twice.
  {
    const s=make();s.rows=[{token:'p:1',kind:'part',quantity:7,missing:0,lent:5}];s.session.order=['p:1'];
    const after=merge(s,{partial:true,session:plain(s.session),rows:[{token:'p:1',quantity:12,missing:0}]});
    assert.equal(after.rows[0].lent,0);assert.equal(summary(after).total,12);
  }
  // #1824: a line that came back has no row on the page: the reply's row is appended once, and a row the page has is not doubled.
  {
    const s=make();s.rows=[{token:'p:2',kind:'part',quantity:2,missing:0}];s.session.order=['p:2'];s.lent_lines=[{token:'p:1',quantity:10,image:77}];
    const after=merge(s,{partial:true,session:plain(s.session),lent:0,lent_lines:[],rows:[{token:'p:1',kind:'part',quantity:10,missing:0},{token:'p:2',quantity:2,missing:1}]});
    assert.deepEqual(plain(after.rows.map(r=>[r.token,r.quantity,r.missing])),[['p:2',2,1],['p:1',10,0]]);
    assert.equal(after.rows[1].image,77);
    assert.equal(summary(after).total,12);
  }
  // #1824: the damaged pieces of a finished check are those of answered lines only.
  {
    const s=make();s.rows=[{token:'p:1',kind:'part',quantity:4,missing:0,damaged:1},{token:'p:2',kind:'part',quantity:3,missing:0,damaged:2}];
    s.session.answers={'p:1':'answered'};
    assert.deepEqual(plain(context.window.BrickChecker.endCounts(s)),{found:4,damaged:1,missing:0,open:3});
  }
  console.log('Brick Work lent pieces passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
