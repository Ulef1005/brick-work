const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const request=fs.readFileSync('static/web/toni/bw-request.js','utf8');
const source=fs.readFileSync('static/web/toni/bw-collection.js','utf8').split('// Fetch prices in place;')[1].split('\n').slice(1).join('\n');
class Node {
  constructor(){this.dataset={};this.nodes={};this.textContent='';this.attrs={};this.children=[];}
  querySelector(s){return this.nodes[s]||null;}
  setAttribute(k,v){this.attrs[k]=v;}
  hasAttribute(k){return k in this.attrs;}
  append(n){this.children.push(n);}
  remove(){this.removed=true;}
}
async function fetchCase({priced=139,lines=145,failed=false,pending=false,states=null,detached=false,remaining=0,lostPoll=false,cause=null,causeOf=null}={}){
  const button=new Node(),scope=new Node(),status=new Node(),old=new Node(),fresh=new Node(),updated=new Node(),newButton=new Node(),newStatus=new Node();
  button.dataset={bcFetchPrices:'[1,2,3]',refreshUrl:'/refresh'};button.textContent='Fetch part prices';
  old.dataset={priced:'4',unpricedItemsCount:String(3+remaining)};updated.dataset={priced:String(priced),lines:String(lines)};
  if(pending)updated.setAttribute('data-bc-partout-pending','');
  scope.nodes['[data-bc-fetch-status]']=status;
  updated.nodes={'[data-bc-fetch-prices]':newButton,'[data-bc-fetch-status]':newStatus};
  fresh.nodes['[data-bc-partout]']=updated;
  let replaced=null,listener,calls=[],waits=0;const every=[];
  const live={replaceWith:n=>{replaced=n;every.push(n);}};scope.closest=()=>detached?null:live;
  button.closest=s=>s==='[data-bc-fetch-scope]'?scope:old;
  const context={document:{addEventListener:(event,fn)=>{listener=fn;},getElementById:()=>({dataset:{csrf:'token'}}),querySelector:()=>live,createElement:()=>new Node()},
    location:{href:'/collection/item/1?copy=Alex'},DOMParser:class{parseFromString(){return {querySelector:()=>fresh};}},
    setTimeout:fn=>{waits++;fn();},
    fetch:async(url,options)=>{
      calls.push({url,options});
      if(url==='/refresh')return {ok:!failed,status:failed?400:200,json:async()=>failed?{message:'Could not queue'}:{status_urls:states?states.map((_,i)=>'/job/'+i):['/job/1']}};
      if(url.startsWith('/job/')&&lostPoll){if(lostPoll==='empty')return {ok:true,status:200,json:async()=>({})};throw new TypeError('Failed to fetch');}
      if(url.startsWith('/job/'))return {ok:true,status:200,json:async()=>({events:[null,...(cause&&(causeOf===null||url.endsWith('/'+causeOf))?[{step:'market_price',state:'failed',message:cause,job_state:'failed'}]:[]),{step:null,job_state:states?states[Number(url.split('/').pop())]:(waits?'done':'running')}]})};
      return {ok:true,status:200,text:async()=>'<section>Prices</section>'};
    }};
  vm.runInNewContext(request+source,context);
  const operation=listener({target:{closest:()=>button}});
  assert.equal(button.disabled,true);assert.equal(button.textContent,'Fetching 3 part prices');
  assert.equal(scope.attrs['aria-busy'],'true');
  // Disabled buttons cannot queue another refresh.
  await listener({target:{closest:()=>button}});
  await operation;
  assert.equal(calls.filter(c=>c.url==='/refresh').length,1);
  assert.equal(scope.attrs['aria-busy'],'false');
  if(failed){assert.equal(button.disabled,false);assert.equal(button.textContent,'Fetch part prices');assert.equal(status.textContent,'Could not queue');assert.equal(status.dataset.state,'error');assert.equal(replaced,null);return;}
  if(lostPoll){assert.equal(status.textContent,(lostPoll==='empty'?'Something went wrong.':'No connection.')+' Try again.');assert.equal(button.disabled,false);return;}   // the refresh is queued: only reading it failed
  assert.equal(replaced,fresh);assert.equal(every.length,3);assert.equal(button.disabled,false);   // the Prices card, then a wish page's answer and state tag (#654)
  assert.equal(waits,states?0:1);
  const budget=states?.includes('waiting_for_budget'),bad=states?.filter(s=>['failed','cancelled'].includes(s)).length;
  assert.equal(!!newButton.removed,!budget&&!bad&&!remaining);
  const note=updated.children[0].textContent;
  if(budget)assert.match(note,/BrickLink budget reached · the worker continues later/);
  // #1888: the cause of a job that failed is said once, and one job's cause stands for its count; a job that is done keeps its old cause to itself.
  const named=!!cause&&(causeOf===null||['failed','cancelled'].includes(states[causeOf]));
  assert.equal(cause?note.split(cause).length-1:0,named?1:0);
  if(bad)(bad===1&&named?assert.doesNotMatch:assert.match)(note,new RegExp(`${bad} price refresh jobs failed`));
  assert.equal(updated.children[0].dataset.state,bad?'error':undefined);   // a failed or cancelled job is said in the danger colour (R2-04)
  if(remaining){assert.match(note,new RegExp(`${remaining} parts remain to fetch`));assert.doesNotMatch(note,/no sales yet/);}
  else if(!budget&&!bad&&lines>priced)assert.match(note,/parts have no sales yet/);
}
// #1824: the build state sheet, the edit sheet and the question "Part out", on the part of the script before the price fetch.
const sheets=fs.readFileSync('static/web/toni/bw-collection.js','utf8').split('// Fetch prices in place;')[0];
const questionKey='bw-part-out-question';
const pageSentence='Fishing Cutter, Copy 1 is dissolved. 172 parts and 1 minifigure moved to loose stock.';
class Part extends Node {
  constructor(dataset={},nodes={}){super();this.dataset=dataset;this.nodes=nodes;this.lists={};this.near={};this.handlers={};this.open=false;this.resets=0;}
  querySelectorAll(s){return this.lists[s]||[];}
  closest(s){return this.near[s]||null;}
  append(...n){this.children.push(...n);}
  addEventListener(type,fn){(this.handlers[type]||=[]).push(fn);}
  async fire(type){for(const fn of this.handlers[type]||[])await fn({target:this,preventDefault(){}});}
  showModal(){this.open=true;}
  close(){this.open=false;}
  reset(){this.resets++;}
}
// `stored` is the copy's state as the page has it, `buildState` the edit form's older attribute, `full` a storage that takes nothing more.
function sheetPage({stored='',buildState,choices=['keep','dissolve'],answer={},storage={},full=false}={}){
  const sent=[],went=[],kept=new Map(Object.entries(storage)),identity='{"entity":"copy","ids":["copy-1"]}';
  const note=new Part(),message=new Part(),loose=new Part();message.near['[data-bc-note]']=note;note.nodes['[data-bc-loose]']=loose;
  const options=choices.map(value=>Object.assign(new Part({word:value==='keep'?'Keep as donor':'Dissolve copy'}),{value}));
  const questionStatus=new Part(),questionForm=new Part({},{'[name=part_out]:checked':options[0],'[name=part_out][value=keep]':options.find(o=>o.value==='keep')});
  const question=new Part({copy:'copy-1',keepLead:'Copy 1 is now a donor.',available:'169',dissolveMessage:pageSentence},
    {form:questionForm,'[data-bc-part-out-go]':new Part(),'[data-bc-part-out-message]':questionStatus});
  const stateSheet=new Part(),chosen=Object.assign(new Part({word:'Parted out'}),{value:'parted_out'});stateSheet.open=true;
  const stateForm=new Part({bcAction:'save',bcBuildCopy:'Copy 1',bcStored:stored,identity},{'[name=build_state]:checked':chosen});stateForm.near.dialog=stateSheet;
  const editStatus=new Part(),editForm=new Part({bcAction:'save',bcStored:stored,identity,...(buildState===undefined?{}:{buildState})},{'[data-bc-form-message]':editStatus});
  editForm.values={note:'kept',completeness:'incomplete',build_state:'parted_out'};
  const root=new Part({saveUrl:'/collection/save/ACTION',csrf:'t',backUrl:'/collection/sets'},{'[data-bc-message]':message,'[data-bc-undo]':new Part(),'#bc-part-out':question});
  root.lists['form[data-bc-action]']=[stateForm,editForm];
  const BrickRequest={say:e=>e.message,cause:e=>e.message,send:async(url,data)=>{sent.push([url,JSON.parse(JSON.stringify(data))]);return {event_id:'event-9',message:'Saved',...answer};}};
  const context={URLSearchParams,setTimeout,
    window:{BrickFormatting:{nowrapTail:s=>s,resultCount:()=>''},BrickRequest,BrickWidths:{},addEventListener(){}},
    BrickRequest,
    document:{querySelector:s=>s==='#bw-collection'?root:null,querySelectorAll:()=>[],getElementById:()=>null,createElement:()=>new Part(),addEventListener(){}},
    location:{pathname:'/collection/item/7',search:'?copy=copy-1',hash:'',reload(){went.push('reload');},set href(v){went.push(v);}},
    sessionStorage:{getItem:k=>kept.has(k)?kept.get(k):null,setItem(k,v){if(full)throw new Error('QuotaExceededError');kept.set(k,String(v));},removeItem:k=>kept.delete(k)},
    FormData:class{constructor(form){this.rows=Object.entries(form.values||{});}[Symbol.iterator](){return this.rows[Symbol.iterator]();}}};
  vm.runInNewContext(sheets,context);
  const said=()=>message.textContent+message.children.map(n=>typeof n==='string'?n:n.textContent).join('');
  const answerWith=async value=>{questionForm.nodes['[name=part_out]:checked']=options.find(o=>o.value===value);await questionForm.fire('submit');};
  return {sent,went,kept,question,questionStatus,stateSheet,stateForm,editForm,editStatus,said,answerWith};
}
async function sheetCases(){
  // The state sheet: Parted out again on a donor does nothing; on another copy it opens the question.
  let page=sheetPage({stored:'parted_out'});await page.stateForm.fire('submit');
  assert.equal(page.sent.length,0);assert.equal(page.question.open,false);assert.equal(page.stateSheet.open,false);
  assert.equal(page.stateForm.resets,1);assert.equal(page.said(),'');assert.equal(page.went.length,0);
  page=sheetPage({stored:'built'});await page.stateForm.fire('submit');
  assert.equal(page.sent.length,0);assert.equal(page.question.open,true);assert.equal(page.stateSheet.open,false);
  // The edit sheet: the other fields are saved, Parted out kept on a donor is neither sent nor asked about.
  for(const buildState of ['parted_out',undefined]){
    page=sheetPage({stored:'parted_out',buildState});await page.editForm.fire('submit');
    assert.equal(page.sent.length,1);assert.equal(page.sent[0][0],'/collection/save/save');
    assert.equal(page.sent[0][1].values.note,'kept');assert.equal('build_state' in page.sent[0][1].values,false);
    assert.equal(page.kept.has(questionKey),false);assert.equal(page.question.open,false);assert.deepEqual(page.went,['reload']);
  }
  page=sheetPage({stored:'built',buildState:'built'});await page.editForm.fire('submit');
  assert.equal('build_state' in page.sent[0][1].values,false);assert.equal(page.kept.get(questionKey),'copy-1');
  // Keep: the number is the server's, the page's (169) only without one.
  for(const [answer,text] of [[{available:8},'8 parts are'],[{available:1},'1 part is'],[{available:0},'0 parts are'],[{},'169 parts are']]){
    page=sheetPage({answer});await page.answerWith('keep');
    assert.deepEqual(page.sent,[['/collection/save/part-out',{copy_id:'copy-1',mode:'keep'}]]);
    assert.equal(page.said(),`Copy 1 is now a donor. ${text} available.`);assert.deepEqual(page.went,['reload']);
  }
  // A storage that refuses the receipt does not turn a finished write into a failure.
  page=sheetPage({answer:{moved:3,damaged:1,figures:0},full:true});await page.answerWith('dissolve');
  assert.equal(page.said(),'Fishing Cutter, Copy 1 is dissolved. 4 parts moved to loose stock.');
  assert.equal(page.questionStatus.textContent,'Saving');assert.deepEqual(page.went,['/collection/sets']);
  page=sheetPage({stored:'built',buildState:'built',full:true});await page.editForm.fire('submit');
  // the question cannot wait for the next page, so it opens on this one
  assert.deepEqual(page.went,[]);assert.equal(page.question.open,true);
  // The question after a reload: only for this page's copy, and never the one of a donor.
  page=sheetPage({storage:{[questionKey]:'copy-2'}});
  assert.equal(page.question.open,false);assert.equal(page.kept.get(questionKey),'copy-2');
  page=sheetPage({storage:{[questionKey]:'copy-1'}});
  assert.equal(page.question.open,true);assert.equal(page.kept.has(questionKey),false);
  page=sheetPage({stored:'parted_out',choices:['dissolve'],storage:{[questionKey]:'copy-1'}});
  assert.equal(page.question.open,false);assert.equal(page.kept.has(questionKey),false);
  // Dissolve: the minifigures are the server's; without the count the page's whole sentence stands.
  for(const [figures,text] of [[0,'4 parts'],[1,'4 parts and 1 minifigure'],[2,'4 parts and 2 minifigures']]){
    page=sheetPage({answer:{moved:3,damaged:1,figures}});await page.answerWith('dissolve');
    assert.equal(page.said(),`Fishing Cutter, Copy 1 is dissolved. ${text} moved to loose stock.`);
  }
  page=sheetPage({answer:{moved:3,damaged:1}});await page.answerWith('dissolve');assert.equal(page.said(),pageSentence);
}
(async()=>{
  await sheetCases();
  await fetchCase({states:['waiting_for_budget']});await fetchCase({states:['done','failed','cancelled']});await fetchCase({states:['failed'],cause:'BrickLink did not answer · timeout'});await fetchCase({states:['failed','failed'],cause:'BrickLink did not answer · timeout'});await fetchCase({states:['cancelled','done'],cause:'BrickLink did not answer',causeOf:1});await fetchCase({states:['cancelled','failed'],cause:'BrickLink did not answer',causeOf:1});await fetchCase({detached:true});await fetchCase({remaining:201});
  await fetchCase();await fetchCase({priced:128,pending:true});await fetchCase({priced:145});await fetchCase({failed:true});await fetchCase({lostPoll:true});await fetchCase({lostPoll:'empty'});
  const context={window:{},document:{querySelector:()=>null}};
  vm.runInNewContext(request+fs.readFileSync('static/web/toni/bw-planning.js','utf8'),context);
  const filter=context.window.BrickPlanning.filter;
  const rows=[{number:'20',partout:null},{number:'10',partout:'96.40'},{number:'2',partout:'141.00'},{number:'1',partout:null}];
  assert.deepEqual(Array.from(filter(rows,'',{},'partout'),r=>r.number),['2','10','1','20']);
  assert.deepEqual(Array.from(filter(rows,'',{},'partout',false),r=>r.number),['10','2','1','20']);
  assert.deepEqual(Array.from(filter(rows.map(r=>({...r,partout:null})),'',{},'partout'),r=>r.number),['1','2','10','20']);
  console.log('part-out runtime passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
