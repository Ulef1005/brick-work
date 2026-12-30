const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');

const shared=fs.readFileSync('static/web/toni/bw-custom-parts.js','utf8');
const source=fs.readFileSync('static/web/toni/bw-custom-set.js','utf8');

class Node {
  constructor(document,tag='div'){
    Object.assign(this,{document,tag,listeners:{},dataset:{},attributes:{},style:{},children:[],own:'',value:'',className:'',hidden:false,checked:false,files:[],clicks:0,off:false});
    this.classList={
      contains:name=>this.className.split(' ').includes(name),
      toggle:(name,on)=>{const names=this.className.split(' ').filter(item=>item&&item!==name);if(on)names.push(name);this.className=names.join(' ');},
    };
  }
  get textContent(){return this.children.length?this.children.map(child=>child.textContent).join(''):this.own;}
  set textContent(text){this.children=[];this.own=String(text);}
  get disabled(){return this.off;}
  // A browser drops the focus of a button that is disabled.
  set disabled(on){this.off=on;if(on&&this.document.activeElement===this)this.document.activeElement=this.document.body;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.own='';this.children=nodes;}
  setAttribute(name,value){this.attributes[name]=String(value);}
  getAttribute(name){return name in this.attributes?this.attributes[name]:null;}
  removeAttribute(name){delete this.attributes[name];}
  addEventListener(type,fn){this.listeners[type]=fn;}
  fire(type){
    const event={prevented:false,preventDefault(){this.prevented=true;}};
    if(type==='submit'){const result=this.listeners[type](event);assert.equal(event.prevented,true,'the page is not submitted');return result;}
    return this.listeners[type]&&this.listeners[type](event);
  }
  click(){
    if(this.off)return undefined;
    this.clicks+=1;
    if(this.onclick)return this.onclick();
    return this.fire('click');
  }
  focus(){if(!this.off)this.document.activeElement=this;}
  querySelectorAll(tag){return this.children.flatMap(child=>[...(child.tag===tag?[child]:[]),...(child.querySelectorAll?child.querySelectorAll(tag):[])]);}
  querySelector(tag){return this.querySelectorAll(tag)[0]||null;}
}
class FormDataMock {
  constructor(){this.entries=[];}
  append(k,v){this.entries.push([k,v]);}
  get(k){const found=this.entries.find(entry=>entry[0]===k);return found?found[1]:undefined;}
  has(k){return this.entries.some(entry=>entry[0]===k);}
}

const BUTTONS=['cs-photo-choose','cs-photo-remove','cs-next-1','cs-parts-choose','cs-skip','cs-parts-change','cs-check-more','cs-check-all','cs-matched-more','cs-unmatched-more','cs-back-2','cs-next-2','cs-pdf-choose','cs-pdf-change','cs-pdf-remove','cs-back-3','cs-add','cs-undo'];
const OTHERS=['cs-lead','cs-pstep','cs-status','cs-step-1','cs-step-2','cs-step-3','cs-done','cs-title-1','cs-title-2','cs-title-3','cs-title-done','cs-kind-own','cs-kind-published','cs-name','cs-number','cs-designer','cs-link','cs-licence','cs-photo-file','cs-photo-none','cs-photo-image','cs-photo-name','cs-parts-file','cs-parts-note','cs-parts-pick','cs-parts-chosen','cs-parts-name','cs-parts-facts','cs-parts-format','cs-parts-lines','cs-parts-parts','cs-check','cs-check-title','cs-check-text','cs-check-rows','cs-matched','cs-matched-title','cs-matched-rows','cs-matched-text','cs-unmatched','cs-unmatched-title','cs-unmatched-text','cs-unmatched-rows','cs-none','cs-pdf-file','cs-pdf-note','cs-pdf-chosen','cs-pdf-name','cs-pdf-size','cs-sum-set-row','cs-sum-parts-row','cs-sum-unmatched-row','cs-sum-copies-row','cs-sum-set','cs-sum-parts','cs-sum-unmatched','cs-sum-copies','cs-open','cs-undone','cs-error-name','cs-error-number','cs-error-designer','cs-error-link','cs-error-licence','cs-error-photo','cs-error-parts','cs-error-pdf','cs-error-add','cs-error-1','cs-error-2','cs-error-undo'];
const HIDDEN=['cs-parts-note','cs-pdf-note','cs-step-2','cs-step-3','cs-done','cs-photo-remove','cs-photo-image','cs-photo-name','cs-parts-chosen','cs-parts-facts','cs-check','cs-matched','cs-unmatched','cs-none','cs-next-2','cs-pdf-chosen','cs-undone'];

const page=()=>{
  const document={activeElement:null},nodes={},sent=[],revoked=[];
  const make=(tag,id)=>{const node=new Node(document,tag);if(id)nodes[id]=node;return node;};
  document.body=make('body');
  document.activeElement=document.body;
  const root=make('div','bw-custom-set');
  Object.assign(root.dataset,{url:'/write',detailsUrl:'/details',partsUrl:'/parts',undoUrl:'/undo',csrf:'token',request:'key-1',colours:JSON.stringify([{color_id:1,name:'White',rgb:'FFFFFF'},{color_id:4,name:'Red',rgb:'C91A09'}]),nextNumber:'BW-1',badFile:'Wrong kind.',tooLarge:'Too large.',badPhoto:'Bad photo.',badPdf:'Bad PDF.'});
  BUTTONS.forEach(id=>root.append(make('button',id)));
  OTHERS.forEach(id=>root.append(make('div',id)));
  const steps=make('ol','cs-steps');
  steps.append(...[1,2,3].map(n=>{const item=make('li');item.dataset.step=String(n);item.append(make('i'));return item;}));
  const bars=make('div','cs-pseg');
  bars.append(make('span'),make('span'),make('span'));
  root.append(steps,bars);
  HIDDEN.forEach(id=>{nodes[id].hidden=true;});
  nodes['cs-lead'].textContent='Lead sentence.';
  nodes['cs-kind-published'].checked=true;
  Object.assign(document,{getElementById:id=>nodes[id]||null,createElement:tag=>new Node(document,tag),createTextNode:text=>({textContent:String(text)})});
  const window={BrickRequest:{
    send:(url,form,options)=>new Promise((resolve,reject)=>sent.push({url,form,options,resolve,reject})),
    say:(error,task)=>error.kind==='said'?error.message:'No connection. '+task,
    ink:()=>'#000000',
  }};
  let made=0;
  const URLMock={createObjectURL:()=>'blob:'+(made+=1),revokeObjectURL:url=>revoked.push(url)};
  const context=vm.createContext({document,window,FormData:FormDataMock,URL:URLMock});
  vm.runInContext(shared,context);
  vm.runInContext(source,context);
  const $=id=>{assert.ok(nodes[id],'no element '+id);return nodes[id];};
  const choose=(id,file)=>{$(id).files=[file];return $(id).fire('change');};
  const submit=n=>$('cs-step-'+n).fire('submit');
  const partsFile=(name='list.csv',size=100)=>choose('cs-parts-file',{name,size});
  const pdfFile=(name='steps.pdf',size=100,head='%PDF')=>choose('cs-pdf-file',{name,size,slice:()=>({text:()=>Promise.resolve(head)})});
  const type=(field,text)=>{$('cs-'+field).value=text;$('cs-'+field).fire('input');};
  const toStep2=async()=>{type('name','Castle');type('number','10-1');const going=submit(1);sent.at(-1).resolve({ok:true});await going;};
  const read=async answer=>{const reading=partsFile();sent.at(-1).resolve(answer);await reading;};
  return {$,document,sent,revoked,choose,submit,partsFile,pdfFile,type,toStep2,read};
};

const failure=(kind,message,refusals)=>Object.assign(new Error(message||''),{kind,data:refusals?{error:message,refusals}:null});
const entry=(position,quantity,item=true)=>({position,raw_number:'r'+position,raw_color:item?'4':'14',raw_name:'',quantity,is_spare:false,item:item?{id:position,kind:'part',number:'n'+position,name:'Brick '+position,color:{id:4,name:'Red'}}:null});
const group=(entries,pieces)=>({lines:entries.length,parts:pieces===undefined?entries.reduce((sum,item)=>sum+item.quantity,0):pieces,entries});
const lines=(n,from,item=true,quantity=1)=>Array.from({length:n},(_,i)=>entry(from+i,quantity,item));
const answer=(matched,check,unmatched)=>({format:'Rebrickable CSV',digest:'abc',matched:group(matched),to_confirm:group(check),not_matched:group(unmatched)});
const buttons=(p,i)=>p.$('cs-check-rows').children[i].querySelectorAll('button');
const pressed=(p,i)=>buttons(p,i).map(button=>button.getAttribute('aria-pressed'));
const shown=(p,id)=>p.$(id).children.filter(node=>!node.hidden).length;

(async()=>{
  // Without the root the script does nothing.
  vm.runInNewContext(source,{document:{getElementById:()=>null}});

  // The first load: nothing is sent, no focus move, no announcement; the phone line is filled.
  let p=page();
  assert.equal(p.sent.length,0);
  assert.equal(p.document.activeElement,p.document.body);
  assert.equal(p.$('cs-status').textContent,'');
  assert.equal(p.$('cs-pstep').textContent,'Step 1 of 3 · Details · next: Parts list');
  assert.equal(p.$('cs-pstep').children[1].tag,'strong');
  assert.equal(p.$('cs-lead').textContent,'Lead sentence.');
  assert.deepEqual(p.$('cs-pseg').children.map(bar=>bar.classList.contains('done')),[false,false,false]);
  assert.deepEqual(p.$('cs-pseg').children.map(bar=>bar.classList.contains('on')),[true,false,false]);
  assert.equal(p.$('cs-number').getAttribute('placeholder'),null);

  // The kind decides the placeholder.
  p.$('cs-kind-own').checked=true;p.$('cs-kind-own').fire('change');
  assert.equal(p.$('cs-number').getAttribute('placeholder'),'BW-1');
  p.$('cs-kind-own').checked=false;p.$('cs-kind-published').fire('change');
  assert.equal(p.$('cs-number').getAttribute('placeholder'),null);

  // Step 1: a double press sends once, the refusals go to their fields, the input stays.
  p.type('name','Castle');p.type('link','nope');
  p.$('cs-next-1').focus();
  let going=p.submit(1);
  p.submit(1);
  assert.equal(p.sent.length,1);
  assert.equal(p.sent[0].url,'/details');
  assert.equal(p.sent[0].form.get('own_design'),'');
  assert.equal(p.sent[0].form.get('name'),'Castle');
  assert.equal(p.sent[0].form.has('photo'),false);
  assert.equal(p.sent[0].options.csrf,'token');
  assert.equal(p.$('cs-next-1').disabled,true);
  assert.equal(p.$('cs-photo-choose').disabled,true);
  p.sent[0].reject(failure('said','Two things.',{link:'Not a link. Use https.',number:'Number needed.'}));await going;
  assert.equal(p.$('cs-next-1').disabled,false);
  assert.equal(p.$('cs-step-1').hidden,false);
  assert.equal(p.$('cs-error-link').hidden,false);
  assert.equal(p.$('cs-error-link').children[0].tag,'b');
  assert.equal(p.$('cs-error-link').children[0].textContent,'Not a link.');
  assert.equal(p.$('cs-error-link').children[1].textContent,' Use https.');
  assert.equal(p.$('cs-number').getAttribute('aria-invalid'),'true');
  assert.equal(p.document.activeElement,p.$('cs-number'));
  assert.equal(p.$('cs-name').value,'Castle');
  assert.equal(p.$('cs-link').value,'nope');
  p.type('number','10');
  assert.equal(p.$('cs-error-number').hidden,true);
  assert.equal(p.$('cs-number').getAttribute('aria-invalid'),null);
  assert.equal(p.$('cs-error-link').hidden,false);

  // A photo refusal focuses the choose button; lost connection goes above the foot and the focus comes back.
  going=p.submit(1);p.sent[1].reject(failure('said','No.',{photo:'Not a picture.'}));await going;
  assert.equal(p.document.activeElement,p.$('cs-photo-choose'));
  assert.equal(p.$('cs-error-link').hidden,true);
  p.$('cs-next-1').focus();
  going=p.submit(1);p.sent[2].reject(failure('offline'));await going;
  assert.equal(p.$('cs-error-1').textContent,'No connection. read');
  assert.equal(p.document.activeElement,p.$('cs-next-1'));

  // The photo: too large is not kept, the old address is revoked, a broken image shows the text again.
  p=page();
  p.choose('cs-photo-file',{name:'big.jpg',size:15*1024*1024+1});
  assert.equal(p.$('cs-error-photo').textContent,'Bad photo.');
  assert.equal(p.$('cs-photo-name').hidden,true);
  p.$('cs-photo-file').value='x';
  p.choose('cs-photo-file',{name:'a.jpg',size:15*1024*1024});
  assert.equal(p.$('cs-photo-file').value,'');
  assert.equal(p.$('cs-error-photo').hidden,true);
  assert.equal(p.$('cs-photo-name').textContent,'a.jpg');
  assert.equal(p.$('cs-photo-image').hidden,false);
  assert.equal(p.$('cs-photo-none').hidden,true);
  assert.equal(p.$('cs-photo-remove').hidden,false);
  p.choose('cs-photo-file',{name:'b.jpg',size:10});
  assert.deepEqual(p.revoked,['blob:1']);
  p.$('cs-photo-image').fire('error');
  assert.equal(p.$('cs-photo-image').hidden,true);
  assert.equal(p.$('cs-photo-none').hidden,false);
  p.$('cs-photo-remove').click();
  assert.equal(p.$('cs-photo-remove').hidden,true);
  going=p.submit(1);
  assert.equal(p.sent[0].form.has('photo'),false);

  // Step 2: moving between steps sends nothing more; titles get the focus.
  p=page();await p.toStep2();
  assert.equal(p.$('cs-step-2').hidden,false);
  assert.equal(p.$('cs-step-1').hidden,true);
  assert.equal(p.document.activeElement,p.$('cs-title-2'));
  assert.equal(p.$('cs-status').textContent,'Step 2 of 3 · Parts list');
  assert.equal(p.$('cs-lead').textContent,'Castle · 10-1');
  const marks=p.$('cs-steps').children;
  assert.equal(marks[0].classList.contains('done'),true);
  assert.equal(marks[0].children[0].textContent,'');
  assert.equal(marks[1].getAttribute('aria-current'),'step');
  assert.equal(marks[0].getAttribute('aria-current'),null);
  assert.deepEqual(p.$('cs-pseg').children.map(bar=>bar.classList.contains('done')),[true,false,false]);
  assert.deepEqual(p.$('cs-pseg').children.map(bar=>bar.classList.contains('on')),[false,true,false]);
  p.$('cs-back-2').click();
  assert.equal(p.$('cs-step-1').hidden,false);
  assert.equal(p.$('cs-name').value,'Castle');
  assert.equal(p.$('cs-lead').textContent,'Lead sentence.');
  assert.equal(p.sent.length,1);

  // Wrong ending and size are refused without a request; a refused file leaves the two ways on.
  for(const [name,size,words] of [['notes.txt',10,'Wrong kind.'],['big.io',5*1024*1024+1,'Too large.']]){
    await p.partsFile(name,size);
    assert.equal(p.sent.length,1);
    assert.equal(p.$('cs-error-parts').textContent,words);
    assert.equal(p.$('cs-parts-pick').hidden,false);
    assert.equal(p.$('cs-parts-chosen').hidden,true);
  }
  let reading=p.partsFile('bad.csv');
  assert.equal(p.$('cs-status').textContent,'Reading the file…');
  assert.equal(p.$('cs-parts-note').textContent,'Reading the file…');
  assert.equal(p.$('cs-parts-note').hidden,false);
  p.sent[1].reject(failure('said','No.',{parts:'No lines.'}));await reading;
  assert.equal(p.$('cs-error-parts').textContent,'No lines.');
  assert.equal(p.$('cs-parts-note').hidden,true);
  assert.equal(p.$('cs-parts-pick').hidden,false);
  assert.equal(p.$('cs-next-2').hidden,true);
  reading=p.partsFile();p.sent[2].reject(failure('offline'));await reading;
  assert.equal(p.$('cs-error-2').textContent,'No connection. read');

  // While a read is on its way neither way goes on; an earlier answer does not win.
  const first=p.partsFile('first.csv'),second=p.partsFile('second.csv');
  p.submit(2);
  assert.equal(p.$('cs-step-3').hidden,true);
  p.sent[4].resolve(answer(lines(1,1),[],[]));await second;
  assert.equal(p.$('cs-parts-note').textContent,'Parts list read. 1 line · 1 part. It is saved when you add the set.');
  p.sent[3].resolve(answer(lines(9,1),[],[]));await first;
  assert.equal(p.$('cs-parts-name').textContent,'second.csv');
  assert.equal(p.$('cs-parts-lines').textContent,'1');
  assert.equal(p.sent[4].form.get('parts_file').name,'second.csv');

  // Singular: one line in every group, no "Confirm all".
  p=page();await p.toStep2();
  await p.read(answer(lines(1,1),lines(1,2),lines(1,3,false)));
  assert.equal(p.$('cs-matched-title').textContent,'Matched · 1 line · 1 part');
  assert.equal(p.$('cs-parts-note').textContent,'Parts list read. 3 lines · 3 parts. It is saved when you add the set.');
  assert.equal(p.$('cs-check-title').textContent,'Check these · 1 line · 1 part');
  assert.equal(p.$('cs-unmatched-title').textContent,'Not matched · 1 line · 1 part');
  assert.match(p.$('cs-check-text').textContent,/^This was not found exactly.*A line you do not confirm is kept/);
  assert.match(p.$('cs-unmatched-text').textContent,/^The catalogue does not know this one\./);
  assert.equal(p.$('cs-check-all').hidden,true);
  assert.equal(p.$('cs-check-more').hidden,true);
  assert.equal(p.$('cs-matched-more').hidden,true);
  assert.equal(p.$('cs-none').hidden,true);
  assert.equal(p.$('cs-parts-pick').hidden,true);
  assert.equal(p.$('cs-parts-chosen').hidden,false);
  assert.equal(p.$('cs-parts-facts').hidden,false);
  assert.equal(p.$('cs-parts-format').textContent,'Rebrickable CSV');
  assert.equal(p.$('cs-next-2').hidden,false);

  // Plural, thousands, the rows and the chips.
  p=page();await p.toStep2();
  await p.read(answer([entry(1,1420),...lines(5,2)],lines(6,20,true,2),lines(3,40,false)));
  assert.equal(p.$('cs-matched-title').textContent,'Matched · 6 lines · 1,425 parts');
  assert.equal(p.$('cs-status').textContent,'Matched · 6 lines · 1,425 parts. Check these · 6 lines · 12 parts. Not matched · 3 lines · 3 parts');
  assert.equal(p.$('cs-parts-lines').textContent,'15');
  assert.equal(p.$('cs-parts-parts').textContent,'1,440');
  assert.equal(p.$('cs-parts-note').textContent,'Parts list read. 15 lines · 1,440 parts. It is saved when you add the set.');
  assert.match(p.$('cs-check-text').textContent,/^These were not found exactly/);
  assert.match(p.$('cs-unmatched-text').textContent,/^The catalogue does not know these\./);
  assert.equal(shown(p,'cs-matched-rows'),4);
  assert.equal(shown(p,'cs-check-rows'),2);
  assert.equal(shown(p,'cs-unmatched-rows'),2);
  assert.equal(p.$('cs-matched-more').textContent,'Show all 6 lines');
  assert.equal(p.$('cs-check-more').textContent,'and 4 more lines');
  assert.equal(p.$('cs-unmatched-more').textContent,'and 1 more line');
  for(const [name,at] of [['matched',4],['check',2],['unmatched',2]]){
    p.$('cs-'+name+'-more').click();
    assert.equal(p.$('cs-'+name+'-more').hidden,true);
    assert.equal(shown(p,'cs-'+name+'-rows'),p.$('cs-'+name+'-rows').children.length);
    assert.equal(p.document.activeElement,p.$('cs-'+name+'-rows').children[at]);
    assert.equal(p.document.activeElement.getAttribute('tabindex'),'-1');
  }
  const [tile,id,quantity]=p.$('cs-matched-rows').children[0].children;
  assert.equal(tile.textContent,'Part');
  assert.equal(quantity.textContent,'1,420 ×');
  assert.equal(id.children[1].children[0].style.background,'#C91A09');
  assert.equal(id.children[1].children[0].style.color,'#000000');
  const unknown=p.$('cs-unmatched-rows').children[0];
  assert.equal(unknown.querySelectorAll('div').some(node=>node.className==='ptile'),false);
  assert.equal(unknown.querySelector('b').textContent,'r40');
  assert.equal(unknown.querySelector('span').textContent,'colour 14');

  // Zero lines: the group is hidden whole and left out of the announcement.
  p=page();await p.toStep2();
  await p.read(answer(lines(2,1),[],[]));
  assert.equal(p.$('cs-check').hidden,true);
  assert.equal(p.$('cs-unmatched').hidden,true);
  assert.equal(p.$('cs-status').textContent,'Matched · 2 lines · 2 parts');
  await p.read(answer([],lines(2,1),[]));
  assert.equal(p.$('cs-matched').hidden,true);
  assert.equal(p.$('cs-none').hidden,true);
  assert.equal(p.$('cs-check-all').hidden,false);
  assert.equal(p.$('cs-check-all').textContent,'Confirm all 2 lines');
  await p.read(answer([],[],lines(38,1,false)));
  assert.equal(p.$('cs-none').textContent,'None of the 38 lines is in the catalogue. You can still add the set; the lines are kept under Unresolved items.');
  assert.equal(p.$('cs-none').hidden,false);
  assert.equal(p.$('cs-unmatched-text').hidden,true);
  assert.equal(p.$('cs-unmatched').hidden,false);
  await p.read(answer([],[],lines(1,1,false)));
  assert.equal(p.$('cs-none').textContent,'1 line is not in the catalogue. You can still add the set; the line is kept under Unresolved items.');

  // Confirm, refuse, take back, confirm all; unanswered lines never block.
  p=page();await p.toStep2();
  const mixed=answer(lines(2,1),lines(3,10,true,2),lines(1,20,false,4));
  await p.read(mixed);
  assert.equal(buttons(p,0)[0].getAttribute('aria-label'),'Confirm r10');
  assert.equal(buttons(p,0)[1].getAttribute('aria-label'),'Not this part: r10');
  p.submit(2);
  assert.equal(p.$('cs-step-3').hidden,false);
  assert.equal(p.$('cs-pstep').textContent,'Step 3 of 3 · Instructions');
  assert.equal(p.$('cs-sum-set').textContent,'Castle · 10-1');
  assert.equal(p.$('cs-sum-parts').textContent,'2 lines · 2 parts');
  assert.equal(p.$('cs-sum-unmatched').textContent,'4 lines');
  assert.equal(p.$('cs-sum-copies').textContent,'1 owned');
  p.$('cs-back-3').click();
  buttons(p,0)[0].click();
  buttons(p,1)[1].click();
  assert.deepEqual(pressed(p,0),['true','false']);
  assert.deepEqual(pressed(p,1),['false','true']);
  p.submit(2);
  assert.equal(p.$('cs-sum-parts').textContent,'3 lines · 4 parts');
  assert.equal(p.$('cs-sum-unmatched').textContent,'3 lines');
  let adding=p.submit(3);
  assert.deepEqual(JSON.parse(p.sent.at(-1).form.get('choices')),[{position:10,answer:'confirm'},{position:11,answer:'refuse'}]);
  assert.equal(p.sent.at(-1).form.get('parts_digest'),'abc');
  p.sent.at(-1).reject(failure('offline'));await adding;
  p.$('cs-back-3').click();
  buttons(p,0)[0].click();
  assert.deepEqual(pressed(p,0),['false','false']);
  p.$('cs-check-all').click();
  assert.equal(p.$('cs-status').textContent,'All 3 lines confirmed.');
  for(const i of [0,1,2])assert.deepEqual(pressed(p,i),['true','false']);
  p.submit(2);
  assert.equal(p.$('cs-sum-parts').textContent,'5 lines · 8 parts');
  assert.equal(p.$('cs-sum-unmatched').textContent,'1 line');
  // A new file forgets the answers.
  p.$('cs-back-3').click();
  await p.read(mixed);
  assert.deepEqual(pressed(p,0),['false','false']);

  // Skip sends no parts file, and the rows without content are hidden; a blank own number is the next one.
  p=page();
  p.$('cs-kind-own').checked=true;p.$('cs-kind-published').checked=false;
  p.type('name','Mine');
  going=p.submit(1);p.sent[0].resolve({ok:true});await going;
  assert.equal(p.$('cs-lead').textContent,'Mine · BW-1');
  p.submit(2);
  assert.equal(p.$('cs-sum-set').textContent,'Mine · BW-1');
  assert.equal(p.$('cs-sum-parts-row').hidden,true);
  assert.equal(p.$('cs-sum-unmatched-row').hidden,true);

  // The PDF: the wrong start and the size are not kept; name and size are shown.
  // While the PDF is read, Add waits; Remove and a refused file give it back.
  going=p.pdfFile('steps.pdf');
  assert.equal(p.$('cs-add').disabled,true);
  await going;
  assert.equal(p.$('cs-add').disabled,false);
  going=p.pdfFile('late.pdf');
  p.$('cs-pdf-remove').click();
  assert.equal(p.$('cs-add').disabled,false);
  await going;
  assert.equal(p.$('cs-pdf-chosen').hidden,true);
  await p.pdfFile('x.pdf',100,'PK..');
  assert.equal(p.$('cs-add').disabled,false);
  assert.equal(p.$('cs-error-pdf').textContent,'Bad PDF.');
  assert.equal(p.$('cs-pdf-note').hidden,true);
  assert.equal(p.$('cs-pdf-chosen').hidden,true);
  await p.pdfFile('x.pdf',20*1024*1024+1);
  assert.equal(p.$('cs-pdf-chosen').hidden,true);
  await p.pdfFile('small.pdf',640*1024);
  assert.equal(p.$('cs-pdf-size').textContent,'640 KB');
  assert.equal(p.$('cs-pdf-note').textContent,'PDF chosen. It is saved when you add the set.');
  assert.equal(p.$('cs-status').textContent,'PDF chosen.');
  p.$('cs-pdf-remove').click();
  assert.equal(p.$('cs-pdf-note').hidden,true);
  assert.equal(p.$('cs-status').textContent,'');
  await p.pdfFile('steps.pdf',Math.round(18.2*1024*1024));
  assert.equal(p.$('cs-pdf-note').hidden,false);
  assert.equal(p.$('cs-pdf-size').textContent,'18.2 MB');
  assert.equal(p.$('cs-pdf-name').textContent,'steps.pdf');
  assert.equal(p.$('cs-error-pdf').hidden,true);

  // Add: once, every button off, the same request key after a lost connection.
  p.$('cs-add').focus();
  adding=p.submit(3);
  p.submit(3);
  assert.equal(p.sent.length,2);
  assert.equal(p.sent[1].url,'/write');
  assert.equal(p.sent[1].options.task,'add');
  assert.equal(p.sent[1].form.get('request'),'key-1');
  assert.equal(p.sent[1].form.get('own_design'),'1');
  assert.equal(p.sent[1].form.get('instructions').name,'steps.pdf');
  for(const key of ['parts_file','parts_digest','choices'])assert.equal(p.sent[1].form.has(key),false);
  for(const button of BUTTONS)assert.equal(p.$(button).disabled,true,button);
  p.sent[1].reject(failure('offline'));await adding;
  for(const button of BUTTONS)assert.equal(p.$(button).disabled,false,button);
  assert.equal(p.$('cs-error-add').textContent,'No connection. add');
  assert.equal(p.document.activeElement,p.$('cs-add'));
  adding=p.submit(3);
  assert.equal(p.sent[2].form.get('request'),'key-1');

  // A number refusal goes back to step 1 with everything kept.
  p.sent[2].reject(failure('said','Taken.',{number:'This number is taken.'}));await adding;
  assert.equal(p.$('cs-step-1').hidden,false);
  assert.equal(p.$('cs-step-3').hidden,true);
  assert.equal(p.$('cs-error-number').textContent,'This number is taken.');
  assert.equal(p.document.activeElement,p.$('cs-number'));
  assert.equal(p.$('cs-name').value,'Mine');
  assert.equal(p.$('cs-pdf-name').textContent,'steps.pdf');
  assert.equal(p.$('cs-error-add').hidden,true);

  // A parts refusal keeps the file and the preview.
  p=page();await p.toStep2();await p.read(mixed);p.submit(2);
  await p.pdfFile('steps.pdf');
  assert.equal(p.$('cs-parts-note').hidden,false);
  adding=p.submit(3);p.sent.at(-1).reject(failure('said','No.',{parts:'The list changed.',pdf:'Bad PDF.'}));await adding;
  assert.equal(p.$('cs-parts-note').hidden,true);
  assert.equal(p.$('cs-pdf-note').hidden,true);
  assert.equal(p.$('cs-error-parts').hidden,false);
  assert.equal(p.$('cs-step-2').hidden,false);
  assert.equal(p.$('cs-parts-chosen').hidden,false);
  assert.equal(p.$('cs-check').hidden,false);
  assert.equal(p.document.activeElement,p.$('cs-parts-change'));

  // Success: the receipt, and nothing can be added again.
  p.submit(2);
  adding=p.submit(3);p.sent.at(-1).resolve({name:'Castle',number:'10-1',url:'/sets/5',event_id:77});await adding;
  for(const id of ['cs-step-1','cs-step-2','cs-step-3','cs-steps','cs-pstep','cs-pseg','cs-lead'])assert.equal(p.$(id).hidden,true,id);
  assert.equal(p.$('cs-done').hidden,false);
  assert.equal(p.$('cs-title-done').textContent,'Castle was added.');
  assert.equal(p.$('cs-open').href,'/sets/5');
  assert.equal(p.document.activeElement,p.$('cs-title-done'));
  let count=p.sent.length;
  p.submit(3);p.submit(1);p.submit(2);
  assert.equal(p.sent.length,count);
  assert.equal(p.$('cs-step-3').hidden,true);

  // Undo: a refusal stays at the receipt, then it succeeds.
  let undoing=p.$('cs-undo').click();
  assert.equal(p.sent.at(-1).url,'/undo');
  assert.equal(p.sent.at(-1).form.get('event_id'),77);
  assert.equal(p.sent.at(-1).options.task,'add-undo');
  p.sent.at(-1).reject(failure('said','Cannot undo.'));await undoing;
  assert.equal(p.$('cs-error-undo').textContent,'Cannot undo.');
  assert.equal(p.$('cs-undo').hidden,false);
  undoing=p.$('cs-undo').click();p.sent.at(-1).resolve({message:'This add was undone.'});await undoing;
  assert.equal(p.$('cs-undo').hidden,true);
  assert.equal(p.$('cs-open').hidden,true);
  assert.equal(p.$('cs-undone').hidden,false);
  assert.equal(p.$('cs-undone').textContent,'This add was undone.');
  assert.equal(p.document.activeElement,p.$('cs-undone'));
})().catch(error=>{console.error(error);process.exitCode=1;});
