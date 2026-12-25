const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
class Node {
 constructor(){this.events={};this.dataset={};this.value='';this.hidden=false;this.disabled=false;this.textContent='';}
 addEventListener(name,fn){this.events[name]=fn;}
 querySelector(selector){return this.nodes?.[selector] || null;}
 querySelectorAll(selector){return this.groups?.[selector] || [];}
 async trigger(name='click',extra={}){return this.events[name]?.({preventDefault(){},currentTarget:this,...extra});}
}
const message=new Node(), undo=new Node(),status=new Node(),button=new Node();
const form=new Node();form.dataset={action:'booklets'};form.elements={quantity:{value:'2'},text:{value:'6081\n7286-1'}};form.nodes={'[data-form-message]':status};form.groups={button:[button]};
const found=new Node(),foundStatus=new Node(),badge=new Node(),remaining=new Node(),card=new Node(),assignment=new Node();
assignment.dataset={assignment:'6'};assignment.value='3';assignment.max='3';
card.nodes={'[data-badge]':badge,'[data-remaining]':remaining};card.dataset={need:3};
const dialog={closed:false,close(){this.closed=true;}};
found.dataset={action:'found',identity:JSON.stringify({item_type:'P',item_no:'3020',color_id:11})};
found.elements={quantity:{value:'3'},destination:{value:'set'}};
found.nodes={'[data-form-message]':foundStatus};found.groups={button:[new Node()],'[data-assignment]':[assignment]};
found.closest=selector=>selector==='dialog'?dialog:card;
const root=new Node();root.dataset={mode:'matcher',csrf:'token',url:'/workbench/save/ACTION'};root.nodes={'[data-message]':message,'[data-undo]':undo};root.groups={'form[data-action]':[form,found]};
const doc=new Node();doc.querySelector=()=>root;
let calls=[],reloads=0,fail=false;
const context={window:{},document:doc,location:{reload(){reloads++;}},fetch:async(url,options)=>{calls.push({url,data:JSON.parse(options.body)});return {ok:!fail,status:fail?409:200,json:async()=>fail?{message:'Changed · try again'}:{event_id:42,message:'Saved'}};}};
vm.runInNewContext((fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8')+fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-workbench.js','utf8')),context);
const api=context.window.BrickWorkbench;
assert.equal(api.filterRows([{filterValue:'Light Bluish Gray',rank:0}], '', 'Light Bluish Gray', 'rank').length,1);
assert.equal(api.step(0,-1,5),0);assert.equal(api.step(5,1,5),5);
assert.equal(api.filterRows([{filterValue:'P M',rank:0}], '', 'M', 'rank').length,1);
assert.equal(api.filterRows([{filterValue:'P M',rank:0}], '', 'I', 'rank').length,0);
const rows=[{name:'Plate',number:'3020',colour:'Black',need:3,filterValue:'P',rank:0},{name:'Brick',number:'3004',colour:'Red',need:8,filterValue:'P',rank:1},{name:'Booklet',number:'6081-1',filterValue:'I',rank:2}];
assert.equal(api.filterRows(rows,'black','P','number').length,1);
assert.equal(api.filterRows(rows,'','P','need')[0].number,'3004');
assert.equal(api.filterRows(rows,'','I','rank')[0].name,'Booklet');
// #52: the set list pages 15 at a time.
assert.equal(api.PAGE,15);assert.equal(api.rangeText(40,2),'16 to 30 of 40');assert.equal(api.rangeText(40,3),'31 to 40 of 40');
assert.equal(api.clampPage(40,9),3);assert.equal(api.clampPage(0,2),1);
assert.deepEqual([...api.pageItems(3,1)],[1,2,3]);assert.deepEqual([...api.pageItems(10,5)],[1,'…',4,5,6,'…',10]);
(async()=>{
 fail=true;await form.trigger('submit');assert.equal(status.textContent,'Changed · try again');assert.equal(form.elements.text.value,'6081\n7286-1');assert.equal(button.disabled,false);assert.equal(reloads,0);
 fail=false;await form.trigger('submit');assert.equal(reloads,1);assert.equal(undo.hidden,false);assert.equal(calls[1].data.csrf_token,'token');assert.equal(calls[1].data.quantity,'2');
 await found.trigger('submit');assert.equal(calls[2].url,'/workbench/save/found');assert.equal(calls[2].data.assignments['6'],'3');assert.equal(badge.textContent,'3 found');assert.equal(assignment.max,0);assert.equal(assignment.value,0);assert.equal(dialog.closed,true);assert.equal(reloads,1);
 await undo.trigger();await new Promise(setImmediate);assert.equal(calls[3].url,'/workbench/save/undo');assert.equal(calls[3].data.event_id,42);assert.equal(reloads,2);
 await doc.trigger('keydown',{key:'z',target:{tagName:'BODY'}});await new Promise(setImmediate);assert.equal(calls[4].data.event_id,42);
 // #1792: a dropped connection and a server error page are told in plain words; the typed text stays and the button works again.
 const dropped=async()=>{throw new TypeError('Failed to fetch');},errorPage=async()=>({ok:false,status:500,json:async()=>{throw new SyntaxError('Unexpected token <');}}),reloadsBefore=reloads;
 for(const [answer,text] of [[dropped,'No connection. It is not certain whether this was saved. Check in a new tab; what you typed stays here.'],[errorPage,'Something went wrong on the server. It is not certain whether this was saved. Check in a new tab; what you typed stays here.']]){
  context.fetch=answer;await form.trigger('submit');
  assert.equal(status.textContent,text);assert.equal(message.textContent,text);assert.equal(form.elements.text.value,'6081\n7286-1');assert.equal(form.elements.quantity.value,'2');assert.equal(button.disabled,false);
 }
 context.fetch=dropped;await undo.trigger();await new Promise(setImmediate);
 assert.equal(message.textContent,'No connection. It is not certain whether this was undone. Press Undo again.');assert.equal(undo.disabled,false);assert.equal(reloads,reloadsBefore);
 console.log('Brick Work workbench runtime passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
// Selection mode applies to the complete snapshot, including filtered-out rows.
{
 const selection=new Node(),all=new Node(),choose=new Node(),next=new Node(),copies=[new Node(),new Node()];
 const r=new Node();r.dataset={mode:'picker'};
 r.nodes={'[data-message]':new Node(),'[data-undo]':new Node(),'[data-selection]':selection,'[data-all]':all,'[data-none]':choose,'[data-continue]':next};
 r.groups={'input[name=copy]':copies};
 for(const node of [all,choose])node.setAttribute=(key,value)=>{node[key]=value;};
 const d=new Node();d.querySelector=()=>r;
 vm.runInNewContext((fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8')+fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-workbench.js','utf8')),{window:{},document:d});
 assert.ok(copies.every(c=>c.checked));assert.equal(next.textContent,'Continue · 2 sets');
 choose.trigger();assert.ok(copies.every(c=>!c.checked));assert.equal(choose['aria-pressed'],'true');
 copies[0].checked=true;copies[0].trigger('change');assert.equal(next.textContent,'Continue · 1 set');
 all.trigger();assert.ok(copies.every(c=>c.checked));assert.equal(all['aria-pressed'],'true');
 copies[0].checked=true;copies[1].checked=false;
 vm.runInNewContext((fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8')+fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-workbench.js','utf8')),{window:{},document:d});
 assert.deepEqual(copies.map(c=>c.checked),[true,false]);assert.equal(next.textContent,'Continue · 1 set');
 assert.equal(all['aria-pressed'],'false');assert.equal(choose['aria-pressed'],'true');
}
// Reordering changes DOM/submission order, including with the keyboard drag handle.
{
 const ranking=new Node(),summary=new Node(),r=new Node(),d=new Node();
 r.dataset={mode:'matcher'};r.nodes={'[data-message]':new Node(),'[data-undo]':new Node(),'[data-rank-keys]':ranking,'[data-rank-summary]':summary};d.querySelector=()=>r;
 const make=(key,label,checked,disabled=false)=>{
  const row=new Node(),input=new Node();
  row.dataset={rankKey:key};input.checked=checked;input.disabled=disabled;
  row.nodes={input,'label span':{textContent:label},'[data-rank-position]':new Node(),'[data-drag]':new Node()};
  Object.defineProperty(row,'nextSibling',{get(){return ranking.children[ranking.children.indexOf(row)+1] || null;}});return row;
 };
 const storage=make('storage','Storage',true),colour=make('colour','Colour',true),category=make('category','Category',false),size=make('size','Size',false,true);
 const group=make('group','Category group',false);
 ranking.children=[storage,colour,category,size,group];ranking.insertBefore=(row,target)=>{ranking.children=ranking.children.filter(n=>n!==row);const i=target?ranking.children.indexOf(target):ranking.children.length;ranking.children.splice(i,0,row);};
 vm.runInNewContext((fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8')+fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-workbench.js','utf8')),{window:{},document:d});
 assert.equal(summary.textContent,'Storage, then colour');
 const original=ranking.children.slice();
 size.nodes['[data-drag]'].trigger('keydown',{key:'ArrowUp'});
 assert.deepEqual(ranking.children,original);
 size.trigger('dragstart',{dataTransfer:{setData(){throw Error('Unavailable Size dragged');}}});colour.trigger('drop');
 assert.deepEqual(ranking.children,original);
 category.trigger('dragstart',{dataTransfer:{setData(){}}});size.trigger('drop');
 assert.deepEqual(ranking.children,original);
 // A reason also prevents moving a row independently of the toggle state.
 size.nodes.input.disabled=false;size.nodes['[aria-disabled="true"]']=size.nodes['[data-drag]'];
 size.nodes['[data-drag]'].trigger('keydown',{key:'ArrowUp'});
 assert.deepEqual(ranking.children,original);size.nodes.input.disabled=true;
 colour.nodes['[data-drag]'].trigger('keydown',{key:'ArrowUp'});assert.equal(ranking.children[0],colour);assert.equal(summary.textContent,'Colour, then storage');
 colour.nodes['[data-drag]'].trigger('keydown',{key:'ArrowDown'});assert.equal(ranking.children[1],colour);
 colour.nodes['[data-drag]'].trigger('keydown',{key:'ArrowUp'});
 category.nodes.input.checked=true;category.nodes.input.trigger('change');assert.equal(category.nodes['[data-rank-position]'].textContent,'3');
 category.trigger('dragstart',{dataTransfer:{setData(){}}});colour.trigger('drop');assert.equal(ranking.children[0],category);assert.equal(summary.textContent,'Category, then colour, then storage');
 group.nodes.input.checked=true;group.nodes.input.trigger('change');
 group.trigger('dragstart',{dataTransfer:{setData(){}}});category.trigger('drop');
 assert.equal(ranking.children[0],group);assert.equal(summary.textContent,'Category group, then category, then colour, then storage');
 group.nodes['[data-drag]'].trigger('keydown',{key:'ArrowDown'});assert.equal(ranking.children[1],group);
 size.nodes.input.checked=true;size.nodes.input.trigger('change');assert.ok(!summary.textContent.includes('size'));
 for(const row of ranking.children)row.nodes.input.checked=false;size.nodes.input.trigger('change');assert.equal(summary.textContent,'Default order');
}
// Pick progress, filtering and one responsive form, including inline saves.
{
 const r=new Node(),d=new Node(),list=new Node(),container=new Node(),search=new Node(),filter=new Node(),sort=new Node(),chips=new Node(),back=new Node(),skip=new Node();
 r.dataset={mode:'picker',csrf:'token',url:'/workbench/save/ACTION'};list.dataset={list:'parts'};sort.value='rank';filter.options=[{},{}];sort.focus=()=>{};chips.replaceChildren=()=>{};chips.append=()=>{};
 list.nodes={'[data-rows]':container,'[data-search]':search,'[data-filter]':filter,'[data-sort]':sort,'[data-count]':new Node(),'[data-chips]':chips,'[data-filters]':new Node(),'[data-filter-panel]':new Node(),'[data-sort-toggle]':new Node(),'[data-sort-panel]':new Node()};
 list.nodes['[data-sort-toggle]'].setAttribute=(key,value)=>{list.nodes['[data-sort-toggle]'][key]=value;};list.nodes['[data-sort-panel]'].hidden=true;
 const doneSort=new Node();doneSort.setAttribute=(key,value)=>{doneSort[key]=value;};list.groups={'[data-sort-toggle]':[list.nodes['[data-sort-toggle]'],doneSort]};
 const filterToggle=list.nodes['[data-filters]'],doneFilter=new Node();
 filterToggle.setAttribute=(key,value)=>{filterToggle[key]=value;};doneFilter.setAttribute=(key,value)=>{doneFilter[key]=value;};filter.focus=()=>{};
 list.groups['[data-filters]']=[filterToggle,doneFilter];list.nodes['[data-filter-panel]'].hidden=true;
 const direction=new Node();direction.value='asc';list.nodes['[data-direction]']=direction;
 let isDesktop=false,mediaListener,calls=[];   // the destination form is a dialog at every width (R3-03)
 const cards=[0,1].map(index=>{
  const card=new Node(),selector=new Node(),dialog=new Node(),details=new Node(),form=new Node(),quantity=new Node(),count=new Node(),set=new Node(),loose=new Node(),only=new Node(),assign=new Node(),quantityLabel=new Node(),assignments=new Node(),opener=new Node(),close=new Node();
  card.dataset={name:index?'Brick':'Plate',number:String(3020+index),filterValue:'Black',colour:'Black'};
  count.value=quantity.value='2';assign.value='2';assign.max='2';assign.dataset={assignment:String(index+10)};set.checked=true;
  form.dataset={action:'found',identity:JSON.stringify({item_type:'P',item_no:card.dataset.number,color_id:11})};form.elements={quantity,destination:{value:'set'}};
  const setOption=new Node();form.nodes={'.bw-destination':setOption,'[data-selector-count]':new Node(),'[data-quantity]':quantityLabel,'.bw-assignments':assignments,'input[name=destination]':set,'input[value="set"]':set,'input[value="loose"]':loose,'input[value="list"]':only,'[data-form-message]':new Node()};
  const choices=[set,loose,only].map(input=>({querySelector:()=>input,classList:{toggle(){}}}));
  form.groups={'[data-assignment]':[assign],'input[name=destination]':[set,loose,only],'.bw-destination':choices,button:[new Node()]};
  form.closest=sel=>sel==='dialog'?(isDesktop?null:dialog):card;assign.closest=()=>form;
  const decrement=new Node();decrement.dataset={step:'-1'};decrement.parentNode={querySelector:()=>assign};decrement.closest=()=>form;card.decrement=decrement;
  selector.closest=()=>card;selector.nodes={form,'[data-selector-close]':close};
  details.insertBefore=node=>{node.parentNode=details;};dialog.append=node=>{node.parentNode=dialog;};dialog.close=()=>{dialog.open=false;};dialog.nodes={form};
  opener.click=()=>{dialog.open=true;};set.focus=()=>{};
  card.nodes={'[data-part-position]':new Node(),'[data-part-progress]':new Node(),'[data-selector]':selector,'[data-mobile-selector]':dialog,'.bw-picker-details':details,'[data-found-count]':count,'[data-open]':opener,'form[data-action="found"]':form,'[data-badge]':new Node(),'[data-remaining]':new Node()};
  // the run's parts: the card's own next list (kept apart from the template), the Found ×N button and the stepper
  const box=new Node();const own=()=>({tag:'orig'+index,cloneNode:own});box.children=[own()];box.replaceChildren=(...nodes)=>{box.children=nodes;};box.append=(...nodes)=>{box.children.push(...nodes);};
  const tpl=new Node();tpl.dataset={code:'S-0002',root:'Shelf'};tpl.content={firstElementChild:{cloneNode:()=>({tag:'item'+index})}};
  const foundButton=new Node(),minus=new Node(),plus=new Node(),missing=new Node();foundButton.hasAttribute=()=>false;minus.dataset={runStep:'-1'};plus.dataset={runStep:'1'};minus.closest=plus.closest=missing.closest=()=>card;
  Object.assign(card.nodes,{'[data-next]':box,'template[data-nx-item]':tpl,'[data-run-found]':foundButton});card.box=box;card.foundButton=foundButton;card.minus=minus;card.plus=plus;card.missing=missing;
  card.focus=()=>card.trigger('focus');
  return card;
 });
 container.groups={'[data-row]':cards};container.children=[...cards];container.append=node=>{container.children=container.children.filter(n=>n!==node);container.children.push(node);};
 r.nodes={'[data-message]':new Node(),'[data-back]':back,'[data-skip]':skip,'[data-pick]':list};
 const top=new Node(),label=new Node(),strip=new Node();strip.children=[];strip.append=node=>{node.remove=()=>{strip.children.pop();};strip.children.push(node);};strip.setAttribute=()=>{};Object.defineProperty(strip,'lastChild',{get:()=>strip.children[strip.children.length-1]});top.nodes={'[data-run-label]':label,'[data-run-strip]':strip};
 r.nodes['[data-run-top]']=top;
 r.groups={'[data-run-step]':cards.flatMap(c=>[c.minus,c.plus]),'[data-run-missing]':cards.map(c=>c.missing),'[data-assignment]':cards.flatMap(c=>c.nodes['form[data-action="found"]'].groups['[data-assignment]']),'[data-step]':cards.map(c=>c.decrement),'[data-list]':[list],'[data-selector]':cards.map(c=>c.nodes['[data-selector]']),'form[data-action]':cards.map(c=>c.nodes['form[data-action="found"]'])};
 r.querySelector=selector=>selector==='dialog[open]'?cards.map(c=>c.nodes['[data-mobile-selector]']).find(n=>n.open)||null:r.nodes[selector]||null;d.querySelector=()=>r;
 d.createElement=()=>{const n=new Node();n.setAttribute=()=>{};n.append=()=>{};return n;};
 const context={window:{},document:d,matchMedia:()=>({get matches(){return isDesktop;},addEventListener(type,fn){mediaListener=fn;}}),fetch:async(url,options)=>{calls.push(JSON.parse(options.body));return {ok:true,json:async()=>({event_id:99})};}};
 vm.runInNewContext((fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8')+fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-workbench.js','utf8')),context);
 filterToggle.trigger();assert.equal(list.nodes['[data-filter-panel]'].hidden,false);assert.equal(doneFilter['aria-expanded'],'true');
 doneFilter.trigger();assert.equal(list.nodes['[data-filter-panel]'].hidden,true);assert.equal(filterToggle['aria-expanded'],'false');
 list.nodes['[data-sort-toggle]'].trigger();assert.equal(list.nodes['[data-sort-panel]'].hidden,false);
 assert.equal(list.nodes['[data-sort-toggle]']['aria-expanded'],'true');assert.equal(doneSort['aria-expanded'],'true');
 doneSort.trigger();assert.equal(list.nodes['[data-sort-panel]'].hidden,true);
 assert.equal(list.nodes['[data-sort-toggle]']['aria-expanded'],'false');assert.equal(doneSort['aria-expanded'],'false');
 direction.value='desc';direction.trigger('change');assert.equal(cards[1].hidden,false);direction.value='asc';direction.trigger('change');assert.equal(cards[0].hidden,false);
 assert.equal(cards.filter(c=>!c.hidden).length,1);assert.equal(cards[0].nodes['[data-part-position]'].textContent,'Part 1 of 2');
 assert.equal(cards[0].nodes['[data-selector]'].parentNode,cards[0].nodes['[data-mobile-selector]']);
 skip.trigger();assert.equal(cards[1].hidden,false);assert.equal(cards[1].nodes['[data-part-position]'].textContent,'Part 2 of 2');
 back.trigger();assert.equal(cards[0].hidden,false);
 const form=cards[0].nodes['form[data-action="found"]'];
 assert.equal(form.nodes['[data-quantity]'].hidden,true);
 assert.equal(Number(form.nodes['[data-selector-count]'].textContent),2);
 const counter=cards[0].nodes['[data-found-count]'];counter.value='5';counter.trigger('input');assert.equal(Number(form.nodes['[data-selector-count]'].textContent),5);
 form.elements.quantity.value='4';form.elements.quantity.trigger('input');assert.equal(Number(form.nodes['[data-selector-count]'].textContent),4);
 form.nodes['input[value="set"]'].trigger('change');assert.equal(Number(form.nodes['[data-selector-count]'].textContent),2);
 cards[0].decrement.trigger();assert.equal(Number(form.nodes['[data-selector-count]'].textContent),1);
 const allocated=form.groups['[data-assignment]'][0];allocated.value='2';allocated.trigger('input');assert.equal(Number(form.nodes['[data-selector-count]'].textContent),2);
 let prevented=false;d.trigger('keydown',{key:'Enter',target:{tagName:'BUTTON'},preventDefault(){prevented=true;}});assert.equal(prevented,false);
 // #933: Enter on a link (or a span inside one) is left to the browser, so the To check / Unidentified link can be followed.
 for(const stub of [{tagName:'A',closest(){return this;}},{tagName:'SPAN',closest:()=>({tagName:'A'})}]){prevented=false;d.trigger('keydown',{key:'Enter',target:stub,preventDefault(){prevented=true;}});assert.equal(prevented,false,'Enter on '+stub.tagName+' is not taken by the picker');}
 cards[0].nodes['[data-open]'].click();   // the destination keys work while the dialog is open
 d.trigger('keydown',{key:'2',target:{tagName:'INPUT',type:'radio'}});assert.equal(form.nodes['input[value="loose"]'].checked,true);
 form.elements.destination.value='loose';form.nodes['input[value="loose"]'].trigger('change');assert.equal(form.nodes['[data-quantity]'].hidden,false);assert.equal(form.nodes['.bw-assignments'].hidden,true);
 form.elements.destination.value='set';form.nodes['input[value="set"]'].trigger('change');
 const sheet=cards[0].nodes['[data-mobile-selector]'];
 sheet.getBoundingClientRect=()=>({left:100,right:500,top:100,bottom:500});
 const press=(down,up)=>{sheet.trigger('mousedown',{target:sheet,clientX:down[0],clientY:down[1]});sheet.trigger('click',{target:sheet,clientX:up[0],clientY:up[1]});};
 sheet.trigger('click',{target:{},clientX:10,clientY:10});assert.equal(sheet.open,true,'a click on something inside the dialog keeps it');
 press([200,200],[200,200]);assert.equal(sheet.open,true,'a click in the dialog\'s own padding keeps it');
 press([200,200],[10,10]);assert.equal(sheet.open,true,'a drag that starts inside and ends outside keeps it');
 press([10,10],[200,200]);assert.equal(sheet.open,true,'a drag that starts outside and ends inside keeps it');
 press([10,10],[10,10]);assert.equal(sheet.open,false,'a press and release on the backdrop closes it');
 d.trigger('keydown',{key:'Enter',target:{tagName:'BODY'}});assert.equal(sheet.open,true,'Enter opens the closed dialog');
 form.elements.destination.value='list';d.trigger('keydown',{key:'3',target:{tagName:'BODY'}});assert.equal(form.nodes['input[value="list"]'].checked,true);
 cards[0].nodes['[data-selector]'].nodes['[data-selector-close]'].trigger();assert.equal(cards[0].nodes['[data-mobile-selector]'].open,false);
 assert.equal(cards[0].nodes['[data-selector]'].parentNode,cards[0].nodes['[data-mobile-selector]']);
 search.value='Brick';search.trigger('input');assert.equal(list.nodes['[data-count]'].textContent,'1 result');assert.equal(cards[1].nodes['[data-part-position]'].textContent,'Part 1 of 1');
 search.value='';search.trigger('input');
  // the strip and the next parts: a search and a sort change the order, clearing them gives every card its own list back
 assert.equal(label.textContent,'Part 1 / 2');assert.equal(strip.children.length,2);assert.equal(strip.children[0].className,'c');
 search.value='Brick';search.trigger('input');assert.equal(label.textContent,'Part 1 / 1');assert.equal(strip.children.length,1);assert.equal(cards[1].box.children.length,0,'the only part has no next parts');
 search.value='';search.trigger('input');skip.trigger();assert.deepEqual(cards[1].box.children.map(n=>n.tag),['orig1'],'its own next list is back');back.trigger();
 sort.value='name';sort.trigger('change');assert.equal(cards[1].hidden,false);assert.deepEqual(cards[1].box.children.map(n=>n.tag||n.className),['tape','item0'],'sorted by name the next part is the other card');
 sort.value='number';sort.trigger('change');assert.equal(cards[0].hidden,false);skip.trigger();assert.deepEqual(cards[1].box.children.map(n=>n.tag),['orig1'],'sorted by number again, the own list is back');back.trigger();sort.value='rank';sort.trigger('change');
 // the digit keys set the count of the part on screen at once (never a later part's); Found ×0 does not deadlock the keys
 d.trigger('keydown',{key:'1',target:{tagName:'BODY'}});assert.equal(cards[0].foundButton.textContent,'Found ×1');
 skip.trigger();assert.equal(Number(cards[1].nodes['[data-found-count]'].value),2);d.trigger('keydown',{key:'Enter',target:{tagName:'BODY'}});assert.equal(Number(cards[1].nodes['[data-found-count]'].value),2,'Enter keeps part 2\'s own count');cards[1].nodes['[data-mobile-selector]'].close();
 cards[1].minus.trigger();cards[1].minus.trigger();assert.equal(cards[1].foundButton.disabled,true,'Found ×0 is the Missing button');assert.equal(cards[1].foundButton.textContent,'Found ×0');
 d.trigger('keydown',{key:'2',target:{tagName:'BODY'}});assert.equal(cards[1].foundButton.disabled,false);assert.equal(cards[1].foundButton.textContent,'Found ×2');d.trigger('keydown',{key:'Enter',target:{tagName:'BODY'}});assert.equal(cards[1].nodes['[data-mobile-selector]'].open,true);cards[1].nodes['[data-mobile-selector]'].close();
 cards[1].plus.trigger();assert.equal(cards[1].foundButton.textContent,'Found ×2','the count stays inside what is missing');back.trigger();
 // Missing is key M: the part is done, the run moves on
 cards[0].missing.trigger();assert.equal(cards[1].hidden,false);assert.equal(r.nodes['[data-message]'].textContent,'Still missing · count unchanged');assert.equal(strip.children[0].className,'f');assert.equal(strip.children[1].className,'c');back.trigger();
 // a part saved in full has nothing missing: Found ×N stays reachable for surplus pieces, and only loose parts and the pick list are offered
 {const form1=cards[1].nodes['form[data-action="found"]'],assigned=form1.groups['[data-assignment]'][0];skip.trigger();assigned.max='0';assigned.value='0';cards[1].plus.trigger();
  assert.equal(form1.elements.destination.value,'loose');assert.equal(cards[1].foundButton.disabled,false);assert.equal(cards[1].foundButton.textContent,'Found ×3');
  assert.equal(form1.nodes['.bw-destination'].hidden,true,'with nothing missing the set option is not offered');
  cards[1].nodes['[data-open]'].click();const set1=form1.nodes['input[value="set"]'];set1.checked=false;form1.elements.destination.value='loose';d.trigger('keydown',{key:'1',target:{tagName:'BODY'}});assert.equal(set1.checked,false,'key 1 does nothing while the set option is hidden');cards[1].nodes['[data-mobile-selector]'].close();
  assigned.max='2';assigned.value='2';form1.elements.destination.value='set';cards[1].plus.trigger();form1.nodes['.bw-destination'].hidden=false;}

 // the card's Found ×N follows the count written, in every destination
 {const form1=cards[1].nodes['form[data-action="found"]'],assigned=form1.groups['[data-assignment]'][0],button=cards[1].foundButton,count1=cards[1].nodes['[data-found-count]'];
  form1.elements.destination.value='set';form1.nodes['input[value="set"]'].trigger('change');
  form1.elements.destination.value='loose';form1.nodes['input[value="loose"]'].trigger('change');
  for(let i=0;i<12;i++)cards[1].minus.trigger();assert.equal(button.textContent,'Found ×1','loose parts need one piece at least');assert.equal(button.disabled,false);
  d.trigger('keydown',{key:'9',target:{tagName:'BODY'}});assert.equal(button.textContent,'Found ×9','a surplus above what is missing is kept for loose parts');assert.equal(Number(count1.value),9);
  form1.elements.quantity.value='';form1.elements.quantity.trigger('input');assert.equal(Number(form1.elements.quantity.value),9,'an empty value keeps the last valid count');assert.equal(button.textContent,'Found ×9');
  form1.elements.quantity.value='0';form1.elements.quantity.trigger('input');assert.equal(Number(form1.elements.quantity.value),9);assert.equal(button.disabled,false);
  form1.elements.destination.value='set';form1.nodes['input[value="set"]'].trigger('change');assigned.max='2';assigned.value='0';assigned.trigger('input');
  assert.equal(Number(count1.value),0);assert.equal(button.textContent,'Found ×0');assert.equal(button.disabled,true,'the assignment steppers reaching 0 disable Found, as setFound does');
  assigned.value='2';assigned.trigger('input');assert.equal(button.disabled,false);assert.equal(button.textContent,'Found ×2');}
 // no part on screen (a search matches nothing): the digit keys do nothing and say nothing
 {r.nodes['[data-message]'].textContent='before';search.value='zzzz';search.trigger('input');d.trigger('keydown',{key:'3',target:{tagName:'BODY'}});assert.equal(r.nodes['[data-message]'].textContent,'before');search.value='';search.trigger('input');}
 // A desktop count shortcut must keep the set payload equal to its copy allocations.
 const extra=new Node();extra.value='1';extra.max='1';extra.dataset={assignment:'other-copy'};
 form.groups['[data-assignment]'].push(extra);
 form.elements.destination.value='set';form.nodes['input[value="set"]'].trigger('change');
 d.trigger('keydown',{key:'4',target:{tagName:'BODY'}});
 d.trigger('keydown',{key:'Enter',target:{tagName:'BODY'}});
 assert.equal(Number(form.elements.quantity.value),3);
 assert.ok(r.nodes['[data-message]'].textContent.includes('still missing'));
 (async()=>{await form.trigger('submit');assert.equal(calls[0].destination,'set');assert.equal(Number(calls[0].quantity),Object.values(calls[0].assignments).reduce((sum,n)=>sum+Number(n),0));assert.equal(Number(calls[0].quantity),3);assert.equal(cards[1].hidden,false);assert.equal(cards[0].nodes['[data-badge]'].textContent,'3 found');})().catch(error=>{console.error(error);process.exitCode=1;});
}

// #1827: "Taken from" in the Found form: the sentence, the donor's limit, the save and a refused lending.
{
 const script=fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8')+fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-workbench.js','utf8');
 const r=new Node(),d=new Node(),message=new Node(),card=new Node(),selector=new Node(),dialog=new Node(),form=new Node(),count=new Node(),quantity=new Node();
 const note=new Node(),limit=new Node(),confirm=new Node(),status=new Node(),have=new Node(),take=new Node(),loose=new Node();
 const read=node=>(node.parts||[]).map(p=>typeof p==='string'?p:p.textContent).join('');
 for(const node of [note,message])node.replaceChildren=(...parts)=>{node.parts=parts;};
 const assigned=['A · Copy 1','B · Copy 2'].map((name,index)=>{const n=new Node();n.dataset={assignment:String(index+1),lendName:name};n.max='3';n.value=index?'0':'3';n.closest=()=>form;return n;});
 const donor=new Node(),none=new Node();donor.value='d1';donor.checked=false;donor.dataset={have:'5',title:'Cutter · Copy 1'};none.value='';none.checked=true;take.dataset={donor:'d1'};
 quantity.value=count.value='3';confirm.hasAttribute=()=>false;
 form.dataset={action:'found',identity:JSON.stringify({item_id:'p',color_id:11})};form.elements={quantity,destination:{value:'set'}};
 form.nodes={'.bw-destination':new Node(),'[data-selector-count]':new Node(),'[data-quantity]':new Node(),'.bw-assignments':new Node(),'input[value="loose"]':loose,'[data-form-message]':status,'[data-lend-note]':note,'[data-source-limit]':limit,'.bw-confirm':confirm,'[data-have-of="d1"]':have};
 form.groups={'[data-assignment]':assigned,'input[name=source]':[donor,none],button:[confirm]};
 form.closest=sel=>sel==='dialog'?dialog:card;dialog.close=()=>{};dialog.append=()=>{};
 selector.closest=()=>card;selector.nodes={form,'[data-selector-close]':new Node()};
 card.nodes={'[data-found-count]':count,'[data-mobile-selector]':dialog,'[data-badge]':new Node(),'[data-remaining]':new Node(),'[data-take-have]':take,'form[data-action="found"]':form};
 r.dataset={mode:'matcher',csrf:'token',url:'/workbench/save/ACTION'};r.nodes={'[data-message]':message};
 r.groups={'[data-selector]':[selector],'form[data-action]':[form],'[data-assignment]':assigned};
 d.querySelector=()=>r;d.createElement=()=>new Node();
 const calls=[];let reply;
 vm.runInNewContext(script,{window:{},document:d,location:{reload(){}},fetch:async(url,options)=>{calls.push({url,data:JSON.parse(options.body)});return {ok:reply.status===200,status:reply.status,json:async()=>reply.body};}});
 const choose=node=>{donor.checked=node===donor;none.checked=node===none;node.trigger('change');};
 const goes=value=>{form.elements.destination.value=value;assigned[0].trigger('input');};
 const give=(first,second)=>{assigned[0].value=String(first);assigned[1].value=String(second);assigned[0].trigger('input');};
 assert.equal(note.hidden,true,'Not from a donor: no sentence');assert.equal(confirm.disabled,false);
 choose(donor);assert.equal(note.hidden,false);assert.equal(read(note),'Marks 3 parts as lent to A · Copy 1.');
 give(1,0);assert.equal(read(note),'Marks 1 part as lent to A · Copy 1.');
 give(2,1);assert.equal(read(note),'Marks 3 parts as lent to A · Copy 1 and B · Copy 2.');
 form.elements.destination.value='loose';quantity.value='3';quantity.trigger('input');assert.equal(read(note),'Marks 3 parts as lent to loose stock.');
 goes('list');assert.equal(note.hidden,true);assert.equal(confirm.disabled,false);
 donor.dataset.have='2';goes('list');assert.equal(confirm.disabled,false,'the pick list alone lends nothing: no limit');assert.equal(limit.textContent,'');donor.dataset.have='5';
 form.elements.destination.value='set';give(3,0);
 donor.dataset.have='2';give(3,0);assert.equal(confirm.disabled,true);assert.equal(limit.textContent,'Cutter · Copy 1 has only 2 of these parts.');assert.equal(note.hidden,true);
 choose(none);assert.equal(confirm.disabled,false);assert.equal(limit.textContent,'');
 // B is parted out: a donor cannot lend to it, so its line goes away with a donor and comes back without one
 const line=new Node();assigned[1].closest=sel=>sel==='label'?line:form;assigned[1].dataset.noLending='';
 donor.dataset.have='5';give(2,1);choose(donor);assert.equal(line.hidden,true);assert.equal(Number(assigned[1].value),0);assert.equal(Number(assigned[1].max),0);
 assert.equal(Number(assigned[0].value),2,'the counts the user set stay');assert.equal(Number(quantity.value),2);
 choose(none);assert.equal(line.hidden,false);assert.equal(Number(assigned[1].max),3);assert.equal(Number(assigned[0].value),2);assert.equal(Number(assigned[1].value),1);assert.equal(Number(quantity.value),3);
 delete assigned[1].dataset.noLending;donor.dataset.have='2';give(3,0);
 (async()=>{
  reply={status:200,body:{event_id:1,message:'Saved'}};
  choose(donor);await form.trigger('submit');assert.equal(calls.length,0,'more than the donor has is not sent');
  donor.dataset.have='5';choose(donor);
  reply={status:400,body:{message:'Nothing was saved · stock or missing count may have changed. Review and try again.'}};
  await form.trigger('submit');assert.equal(calls[0].url,'/workbench/save/found');assert.equal(calls[0].data.donor_copy_id,'d1');assert.equal(calls[0].data.donor_have,5);assert.equal(calls[0].data.csrf_token,'token');
  assert.equal(status.textContent,reply.body.message);assert.equal(donor.dataset.have,'5');
  const stale='Not lent: only 2 of these parts are left in Cutter · Copy 1.';
  reply={status:409,body:{left:2,message:stale}};
  await form.trigger('submit');assert.equal(status.textContent,stale);assert.equal(message.textContent,stale);assert.equal(donor.dataset.have,'2');assert.equal(have.textContent,'2');assert.equal(take.textContent,'2');
  assert.equal(confirm.disabled,true);assert.equal(limit.textContent,'','the refusal says it already');
  give(2,0);assert.equal(status.textContent,'');assert.equal(confirm.disabled,false);
  reply={status:200,body:{event_id:7,message:'2 × Plate added to A. Lent by Cutter · Copy 1.'}};
  await form.trigger('submit');assert.equal(calls[2].data.donor_have,2);assert.equal(read(message),'2 × Plate added to A. Lent by Cutter · Copy 1.');assert.equal(message.parts[0].textContent,'2 × Plate added to A.');
  assert.equal(donor.dataset.have,'0');assert.equal(none.checked,true,'a used-up donor is no longer chosen');
  form.elements.destination.value='loose';quantity.value='1';quantity.trigger('input');
  reply={status:200,body:{event_id:8,message:'Saved'}};
  await form.trigger('submit');assert.deepEqual(Object.keys(calls[3].data).sort(),['assignments','color_id','csrf_token','destination','item_id','quantity'],'without a donor the body is as before');
 })().catch(error=>{console.error(error);process.exitCode=1;});
}

// Selected picker error pages omit Undo; history and keyboard wiring still initialise.
{
 const r=new Node(),d=new Node(),message=new Node(),historyUndo=new Node();
 r.dataset={mode:'picker',url:'/workbench/save/ACTION'};
 historyUndo.dataset={undoEvent:'71'};
 r.nodes={'[data-message]':message};r.groups={'[data-undo-event]':[historyUndo]};d.querySelector=()=>r;
 const requests=[];
 vm.runInNewContext((fs.readFileSync('static/web/toni/widths.js','utf8')+fs.readFileSync('static/web/toni/bw-request.js','utf8')+fs.readFileSync('static/web/toni/formatting.js','utf8')+fs.readFileSync('static/web/toni/bw-workbench.js','utf8')),{
  window:{},document:d,location:{reload(){}},fetch:async(url,options)=>{requests.push(JSON.parse(options.body));return {ok:true,json:async()=>({})};}
 });
 assert.equal(typeof d.events.keydown,'function');
 d.trigger('keydown',{key:'m',target:{tagName:'BODY'}});
 assert.equal(message.textContent,'Still missing · count unchanged');
 (async()=>{await historyUndo.trigger();assert.equal(requests[0].event_id,'71');})().catch(error=>{console.error(error);process.exitCode=1;});
}
