const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');

const shared=fs.readFileSync('static/web/toni/bw-custom-parts.js','utf8');
const source=fs.readFileSync('static/web/toni/bw-custom-version.js','utf8');

class Node {
  constructor(document,tag='div'){
    Object.assign(this,{document,tag,listeners:{},dataset:{},attributes:{},style:{},children:[],own:'',value:'',className:'',hidden:false,files:[],clicks:0,off:false});
  }
  get textContent(){return this.children.length?this.children.map(child=>child.textContent).join(''):this.own;}
  set textContent(text){this.children=[];this.own=String(text);}
  set innerHTML(text){throw new Error('innerHTML is not used: '+text);}
  get disabled(){return this.off;}
  // A browser drops the focus of a button that is disabled.
  set disabled(on){this.off=on;if(on&&this.document.activeElement===this)this.document.activeElement=this.document.body;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.own='';this.children=nodes;}
  contains(node){return node===this||this.children.some(child=>Boolean(child.contains)&&child.contains(node));}
  setAttribute(name,value){this.attributes[name]=String(value);}
  getAttribute(name){return name in this.attributes?this.attributes[name]:null;}
  hasAttribute(name){return name in this.attributes;}
  removeAttribute(name){delete this.attributes[name];}
  addEventListener(type,fn){this.listeners[type]=fn;}
  fire(type){return this.listeners[type]&&this.listeners[type]({preventDefault(){}});}
  click(){
    if(this.off)return undefined;
    this.clicks+=1;
    if(this.onclick)return this.onclick();
    return this.fire('click');
  }
  focus(){if(!this.off)this.document.activeElement=this;}
  querySelectorAll(tag){return this.children.flatMap(child=>[...(child.tag===tag?[child]:[]),...(child.querySelectorAll?child.querySelectorAll(tag):[])]);}
}
class FormDataMock {
  constructor(){this.entries=[];}
  append(k,v){this.entries.push([k,v]);}
  get(k){const found=this.entries.find(entry=>entry[0]===k);return found?found[1]:undefined;}
  has(k){return this.entries.some(entry=>entry[0]===k);}
}

const page=({full=false}={})=>{
  const document={activeElement:null},nodes={},sent=[],store={'bw-collection-receipt':'older'};
  const make=(tag,id,children=[])=>{const node=new Node(document,tag);if(id)nodes[id]=node;node.append(...children);return node;};
  document.body=make('body');
  document.activeElement=document.body;
  const div=(id,children)=>make('div',id,children);
  const button=id=>make('button',id);
  const card=(name,extra=[])=>div('cs-'+name,[div('cs-'+name+'-title'),...extra,div('cs-'+name+'-rows'),button('cs-'+name+'-more')]);
  const result=div('cs-result',[
    make('h2','cs-info'),make('p','cs-none'),
    div('cs-lines',[card('check',[div('cs-check-text'),button('cs-check-all')]),card('unmatched',[div('cs-unmatched-text')])]),
    card('new'),card('removed'),card('different'),div('cs-copies',[div('cs-copies-text')]),
  ]);
  const root=div('bw-custom-set',[
    div('cs-status'),div('cs-parts-file'),div('cs-parts-pick',[button('cs-parts-choose')]),
    div('cs-parts-chosen',[div('cs-parts-name'),button('cs-parts-change')]),div('cs-parts-note'),div('cs-error-parts'),
    result,div('cs-error-import'),button('cs-import'),
  ]);
  root.setAttribute('data-version','');
  Object.assign(root.dataset,{compareUrl:'/compare',importUrl:'/import',csrf:'token',request:'key',colours:JSON.stringify([{color_id:4,name:'Red',rgb:'C91A09'}]),badFile:'Wrong kind.',tooLarge:'Too large.'});
  ['cs-result','cs-parts-chosen','cs-parts-note','cs-error-parts','cs-error-import'].forEach(id=>{nodes[id].hidden=true;});
  nodes['cs-import'].off=true;
  Object.assign(document,{getElementById:id=>nodes[id]||null,createElement:tag=>new Node(document,tag),createTextNode:text=>({textContent:String(text)})});
  const window={
    location:{href:'http://host/collection/item/5/new-version'},
    sessionStorage:{
      setItem:(key,value)=>{if(full)throw new Error('full');store[key]=value;},
      removeItem:key=>{delete store[key];},
    },
    BrickRequest:{
      send:(url,form,options)=>new Promise((resolve,reject)=>sent.push({url,form,options,resolve,reject})),
      say:(error,task)=>error.kind==='said'?error.message:'No connection. '+task,
      ink:()=>'#000000',
    },
  };
  const context=vm.createContext({document,window,FormData:FormDataMock,URL});
  vm.runInContext(shared,context);
  vm.runInContext(source,context);
  const $=id=>{assert.ok(nodes[id],'no element '+id);return nodes[id];};
  const choose=(name='list.csv',size=100)=>{$('cs-parts-file').files=[{name,size}];return $('cs-parts-file').fire('change');};
  const read=async(found,name)=>{const going=choose(name);sent.at(-1).resolve(found);await going;};
  const press=id=>{$(id).focus();return $(id).click();};
  return {$,document,window,sent,store,choose,read,press};
};

const settle=()=>new Promise(resolve=>setImmediate(resolve));
const failure=(kind,message,refusals)=>Object.assign(new Error(message||''),{kind,data:refusals?{error:message,refusals}:null});
const item=n=>({id:n,kind:'part',number:'n'+n,name:'Brick '+n,color:{id:4,name:'Red'}});
const change=(n,before,after,spare=false)=>({item:item(n),is_spare:spare,before,after});
const changes=entries=>({lines:entries.length,pieces:entries.length,entries});
const open=(n,from,known=true)=>({lines:n,parts:n,entries:Array.from({length:n},(_,i)=>({position:from+i,raw_number:'r'+(from+i),raw_color:'14',raw_name:'',quantity:1,is_spare:false,item:known?item(from+i):null}))});
const answer=(over={})=>Object.assign({format:'Rebrickable CSV',digest:'abc',base_version_id:7,lines:214,parts:1446,
  to_confirm:open(3,10),not_matched:open(1,20,false),
  new:changes([change(1,0,6,true),change(2,0,1),change(3,0,1),change(4,0,1),change(5,0,1)]),
  different:changes([change(6,96,102),change(7,1,2),change(8,1,2),change(9,2,1)]),
  removed:changes([change(30,6,0)]),
  copies_text:['First paragraph.','Second paragraph.']},over);
const none=()=>({to_confirm:open(0,0),not_matched:open(0,0),new:changes([]),different:changes([]),removed:changes([]),copies_text:[]});
const buttons=(p,i)=>p.$('cs-check-rows').children[i].querySelectorAll('button');
const pressButton=(p,i,at)=>{const node=buttons(p,i)[at];node.focus();node.click();return node;};
const shown=(p,id)=>p.$(id).children.filter(node=>!node.hidden).length;
const quantity=row=>row.children.at(-1);
const number=row=>row.children[1].children[1].children.at(-1).textContent;

(async()=>{
  // Without the root the script does nothing.
  vm.runInNewContext(source,{document:{getElementById:()=>null}});

  // Refused by ending or size: nothing is sent.
  let p=page();
  for(const [name,size,words] of [['notes.txt',10,'Wrong kind.'],['big.io',5*1024*1024+1,'Too large.']]){
    p.choose(name,size);
    assert.equal(p.sent.length,0);
    assert.equal(p.$('cs-error-parts').textContent,words);
    assert.equal(p.$('cs-error-parts').hidden,false);
    assert.equal(p.$('cs-parts-chosen').hidden,true);
  }

  // A good file: name and Change at once; a late answer to an earlier choice is dropped.
  p.$('cs-parts-choose').focus();
  const early=p.choose('first.csv');
  assert.equal(p.$('cs-parts-name').textContent,'first.csv');
  assert.equal(p.$('cs-parts-chosen').hidden,false);
  assert.equal(p.$('cs-parts-pick').hidden,true);
  assert.equal(p.$('cs-error-parts').hidden,true);
  assert.equal(p.document.activeElement,p.$('cs-parts-change'));
  assert.equal(p.$('cs-status').textContent,'Reading the file…');
  assert.equal(p.$('cs-parts-note').textContent,'Reading the file…');
  assert.equal(p.sent[0].url,'/compare');
  assert.equal(p.sent[0].options.csrf,'token');
  for(const key of ['parts_digest','choices'])assert.equal(p.sent[0].form.has(key),false);
  const late=p.choose('<b>second</b>.csv');
  assert.equal(p.$('cs-result').hidden,true);
  p.sent[1].resolve(answer());await late;
  p.sent[0].resolve(answer({lines:9,new:changes([])}));await early;
  assert.equal(p.$('cs-info').textContent,'<b>second</b>.csv · 214 lines · 1,446 parts. Nothing has been changed yet.');
  assert.equal(p.$('cs-info').children[0].tag,'b');
  assert.equal(p.$('cs-info').children[0].textContent,'<b>second</b>.csv');
  assert.equal(p.$('cs-parts-note').hidden,true);
  assert.equal(p.$('cs-result').hidden,false);
  assert.equal(p.$('cs-import').disabled,false);
  assert.equal(p.document.activeElement,p.$('cs-info'));

  // The groups, their rows and the copies.
  assert.equal(p.$('cs-new-title').textContent,'New · 5 lines');
  assert.equal(p.$('cs-different-title').textContent,'Different quantity · 4 lines');
  assert.equal(p.$('cs-removed-title').textContent,'No longer in it · 1 line');
  assert.equal(shown(p,'cs-new-rows'),2);
  assert.equal(p.$('cs-new-more').textContent,'and 3 more lines');
  assert.equal(p.$('cs-different-more').textContent,'and 2 more lines');
  assert.equal(p.$('cs-removed-more').hidden,true);
  const [added,plain]=p.$('cs-new-rows').children;
  assert.equal(quantity(added).textContent,'6 ×');
  assert.equal(number(added),'n1 · spare');
  assert.equal(number(plain),'n2');
  assert.equal(quantity(p.$('cs-removed-rows').children[0]).textContent,'6 ×');
  const arrow=quantity(p.$('cs-different-rows').children[0]);
  assert.equal(arrow.textContent,'96 → 102');
  assert.equal(arrow.children.length,0);
  assert.deepEqual(arrow.attributes,{});
  assert.deepEqual(p.$('cs-copies-text').children.map(node=>[node.tag,node.textContent]),[['p','First paragraph.'],['p','Second paragraph.']]);
  assert.equal(p.$('cs-copies').hidden,false);
  assert.equal(p.$('cs-lines').hidden,false);
  assert.equal(p.$('cs-none').hidden,true);
  assert.equal(p.$('cs-check-all').textContent,'Confirm all 3 lines');

  // An answer: compare again with the same file, digest and choices; only groups, copies and base change.
  p.$('cs-new-more').click();
  assert.equal(shown(p,'cs-new-rows'),5);
  let pressedButton=pressButton(p,0,0);
  assert.equal(p.sent.length,3);
  assert.equal(p.sent[2].url,'/compare');
  assert.equal(p.sent[2].form.get('parts_file').name,'<b>second</b>.csv');
  assert.equal(p.sent[2].form.get('parts_digest'),'abc');
  assert.deepEqual(JSON.parse(p.sent[2].form.get('choices')),[{position:10,answer:'confirm'}]);
  assert.equal(p.$('cs-import').disabled,true);
  assert.equal(p.document.activeElement,pressedButton);
  p.$('cs-import').click();
  assert.equal(p.sent.length,3);
  p.sent[2].resolve(answer(Object.assign(none(),{base_version_id:8,lines:1,new:answer().new,removed:changes([change(30,6,0),change(31,1,0)]),copies_text:['Now.']})));
  await settle();
  assert.equal(p.$('cs-import').disabled,false);
  assert.equal(shown(p,'cs-new-rows'),5);
  assert.equal(p.$('cs-new-more').hidden,true);
  assert.equal(p.$('cs-removed-title').textContent,'No longer in it · 2 lines');
  assert.equal(p.$('cs-different').hidden,true);
  assert.equal(p.$('cs-copies-text').textContent,'Now.');
  assert.equal(p.$('cs-check-rows').children.length,3);
  assert.equal(p.$('cs-check').hidden,false);
  assert.equal(p.$('cs-unmatched').hidden,false);
  assert.match(p.$('cs-info').textContent,/214 lines/);
  assert.equal(p.document.activeElement,pressedButton);
  assert.equal(p.$('cs-status').textContent,'New · 5 lines. No longer in it · 2 lines');

  // Taking it back and Confirm all compare again; an older answer is dropped.
  pressButton(p,0,0);
  assert.deepEqual(JSON.parse(p.sent[3].form.get('choices')),[]);
  p.$('cs-check-all').focus();p.$('cs-check-all').click();
  assert.deepEqual(JSON.parse(p.sent[4].form.get('choices')).map(choice=>choice.answer),['confirm','confirm','confirm']);
  assert.equal(p.$('cs-status').textContent,'All 3 lines confirmed.');
  p.sent[3].resolve(answer({copies_text:['Old.']}));await settle();
  assert.equal(p.$('cs-import').disabled,true);
  assert.equal(p.$('cs-copies-text').textContent,'Now.');
  p.sent[4].resolve(answer(Object.assign(none(),{base_version_id:null})));await settle();
  assert.equal(p.$('cs-copies').hidden,true);
  assert.equal(p.document.activeElement,p.$('cs-check-all'));

  // Import: the fields, one send, all buttons locked; a lost answer repeats the key.
  p.press('cs-import');
  p.$('cs-import').fire('click');
  assert.equal(p.sent.length,6);
  let form=p.sent[5].form;
  assert.equal(p.sent[5].url,'/import');
  assert.equal(form.get('parts_file').name,'<b>second</b>.csv');
  assert.equal(form.get('parts_digest'),'abc');
  assert.equal(JSON.parse(form.get('choices')).length,3);
  assert.equal(form.get('base_version_id'),'');
  const key=form.get('request');
  assert.match(key,/^key-\d+$/);
  for(const id of ['cs-import','cs-parts-change','cs-parts-choose','cs-check-all','cs-new-more'])assert.equal(p.$(id).disabled,true,id);
  assert.equal(buttons(p,0)[0].disabled,true);
  p.choose('other.csv');
  assert.equal(p.sent.length,6);
  p.sent[5].reject(failure('offline'));await settle();
  assert.equal(p.$('cs-error-import').textContent,'No connection. repeat');
  assert.equal(p.$('cs-import').disabled,false);
  assert.equal(p.document.activeElement,p.$('cs-import'));
  assert.equal(p.sent.length,6);
  p.press('cs-import');
  assert.equal(p.sent[6].form.get('request'),key);
  assert.equal(p.$('cs-error-import').hidden,true);

  // Refused import: the sentence stays, the comparison is run again silently, the key is new.
  p.$('cs-status').textContent='Before.';
  p.sent[6].reject(failure('said','The list changed.',{import:'The list changed.'}));await settle();
  assert.equal(p.$('cs-error-import').textContent,'The list changed.');
  assert.equal(p.sent[7].url,'/compare');
  assert.equal(p.$('cs-import').disabled,true);
  p.sent[7].resolve(answer({base_version_id:9,copies_text:['Newer.']}));await settle();
  assert.equal(p.$('cs-error-import').textContent,'The list changed.');
  assert.equal(p.$('cs-copies-text').textContent,'Newer.');
  assert.equal(p.$('cs-status').textContent,'Before.');
  assert.equal(p.document.activeElement,p.$('cs-import'));
  p.press('cs-import');
  assert.equal(p.sent[8].form.get('base_version_id'),'9');
  assert.notEqual(p.sent[8].form.get('request'),key);

  // Success: the receipt, the set's page, and the buttons stay locked.
  p.sent[8].resolve({message:'Replaced.',url:'/collection/item/5?from=new',event_id:77});await settle();
  assert.deepEqual(JSON.parse(p.store['bw-collection-receipt']),{message:'Replaced.',event_id:77,screen:'/collection/item/5'});
  assert.equal(p.window.location.href,'/collection/item/5?from=new');
  assert.equal(p.$('cs-import').disabled,true);
  p.$('cs-import').fire('click');
  assert.equal(p.sent.length,9);

  // A storage error removes an older receipt and still goes on.
  p=page({full:true});await p.read(answer());
  p.press('cs-import');p.sent[1].resolve({message:'Replaced.',url:'/set',event_id:1});await settle();
  assert.equal('bw-collection-receipt' in p.store,false);
  assert.equal(p.window.location.href,'/set');

  // A refused import whose comparison is refused too: only that sentence.
  p=page();await p.read(answer());
  p.press('cs-import');
  p.sent[1].reject(failure('said','No.',{import:'No.'}));await settle();
  p.sent[2].reject(failure('said','Gone.',{parts:'Gone.'}));await settle();
  p.sent[3].reject(failure('said','Gone.',{parts:'Gone.'}));await settle();
  assert.equal(p.$('cs-error-import').hidden,true);
  assert.equal(p.$('cs-error-parts').textContent,'Gone.');
  assert.equal(p.$('cs-result').hidden,true);
  assert.equal(p.$('cs-import').disabled,true);
  assert.equal(p.document.activeElement,p.$('cs-parts-change'));

  // An answered line was matched elsewhere: the file is read anew, without the old answers, and the refusal stays.
  p=page();await p.read(answer());
  p.press('cs-import');
  p.sent[1].reject(failure('said','The list changed.',{import:'The list changed.'}));await settle();
  assert.equal(p.sent[2].form.has('choices'),true);
  p.sent[2].reject(failure('said','Nothing to confirm.',{parts:'Line 1 has nothing to confirm.'}));await settle();
  assert.equal(p.sent[3].url,'/compare');
  assert.equal(p.sent[3].form.has('choices'),false);
  p.sent[3].resolve(answer({base_version_id:9}));await settle();
  assert.equal(p.$('cs-error-import').textContent,'The list changed.');
  assert.equal(p.$('cs-error-parts').hidden,true);
  assert.equal(p.$('cs-import').disabled,false);
  p.press('cs-import');
  assert.equal(p.sent[4].form.get('base_version_id'),'9');

  // A refused comparison keeps the file; the focus leaves what is hidden.
  p=page();await p.read(answer());
  pressButton(p,0,1);
  p.sent[1].reject(failure('said','No.',{parts:'No lines.'}));await settle();
  assert.equal(p.$('cs-error-parts').textContent,'No lines.');
  assert.equal(p.$('cs-parts-note').hidden,true);
  assert.equal(p.$('cs-result').hidden,true);
  assert.equal(p.$('cs-import').disabled,true);
  assert.equal(p.$('cs-parts-chosen').hidden,false);
  assert.equal(p.$('cs-parts-name').textContent,'list.csv');
  assert.equal(p.document.activeElement,p.$('cs-parts-change'));

  // After a lost connection the same file is simply chosen again.
  p=page();
  let going=p.choose();p.sent[0].reject(failure('offline'));await going;
  assert.equal(p.$('cs-error-parts').textContent,'No connection. read');
  assert.equal(p.$('cs-parts-note').hidden,true);
  assert.equal(p.$('cs-parts-chosen').hidden,false);
  assert.equal(p.$('cs-parts-file').value,'');
  await p.read(answer());
  assert.equal(p.$('cs-error-parts').hidden,true);
  assert.equal(p.$('cs-result').hidden,false);
  assert.equal(p.document.activeElement,p.$('cs-info'));

  // Nothing in the catalogue, and one line of it.
  p=page();await p.read(answer(Object.assign(none(),{lines:38,parts:38,not_matched:open(38,1,false)})));
  assert.equal(p.$('cs-none').textContent,'None of the 38 lines is in the catalogue. They are kept under Unresolved items.');
  assert.equal(p.$('cs-none').hidden,false);
  assert.equal(p.$('cs-unmatched-text').hidden,true);
  await p.read(answer(Object.assign(none(),{lines:1,parts:1,not_matched:open(1,1,false)})));
  assert.equal(p.$('cs-none').textContent,'1 line is not in the catalogue. It is kept under Unresolved items.');
  assert.equal(p.$('cs-info').textContent,'list.csv · 1 line · 1 part. Nothing has been changed yet.');

  // Both open groups empty: their row is hidden.
  await p.read(answer(none()));
  assert.equal(p.$('cs-lines').hidden,true);
  for(const id of ['cs-new','cs-different','cs-removed','cs-copies','cs-none'])assert.equal(p.$(id).hidden,true,id);
})().catch(error=>{console.error(error);process.exitCode=1;});
