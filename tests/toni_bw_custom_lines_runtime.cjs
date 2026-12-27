const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');

const source=fs.readFileSync('static/web/toni/bw-custom-lines.js','utf8');

class Node {
  constructor(document,tag='div'){
    Object.assign(this,{document,tag,listeners:{},dataset:{},attributes:{},children:[],parts:{},parent:null,own:'',value:'',hidden:false,disabled:false,checked:false,required:false});
  }
  get textContent(){return this.children.length?this.children.map(child=>child.textContent).join(''):this.own;}
  set textContent(text){this.children=[];this.own=String(text);}
  set innerHTML(text){throw new Error('markup is never written');}
  append(...nodes){nodes.forEach(node=>{node.parent=this;});this.children.push(...nodes);}
  replaceChildren(...nodes){this.own='';this.children=[];this.append(...nodes);}
  remove(){this.parent.children=this.parent.children.filter(child=>child!==this);this.parent=null;}
  setAttribute(name,value){this.attributes[name]=String(value);}
  getAttribute(name){return name in this.attributes?this.attributes[name]:null;}
  addEventListener(type,fn){this.listeners[type]=fn;}
  fire(type,more){
    const event={prevented:false,preventDefault(){this.prevented=true;},...more};
    if(this.listeners[type])this.listeners[type](event);
    return event;
  }
  click(){if(!this.disabled)this.fire('click');}
  focus(){this.document.activeElement=this;}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
  querySelectorAll(selector){return [].concat(this.parts[selector]||[]);}
  closest(selector){return this.parts['closest '+selector]||null;}
}

const page=(withForm=true)=>{
  const document={activeElement:null},timers=new Map(),sent=[],forms=[];
  const make=tag=>new Node(document,tag);
  document.createElement=make;
  const form=()=>{
    const node=make('form');
    node.dataset.search='/manage/add/search';
    const part=make('input'),figure=make('input');
    part.value='part';part.checked=true;figure.value='minifigure';
    const names=['[name="line"]','[name="item"]','[data-cl-query]','[data-cl-results]','[data-cl-message]','[data-cl-choice]','[data-cl-colour]','[name="colour"]','[type="submit"]'];
    names.forEach(name=>{node.parts[name]=make('div');});
    node.parts['[name="kind"]']=[part,figure];
    node.parts['[name="colour"]'].required=true;
    forms.push(node);
    return node;
  };
  const section=make('section');
  const lines=[11,12].map(id=>{
    const line=make('li'),button=make('button'),slot=make('div');
    line.dataset.clLine=String(id);
    button.hidden=true;button.setAttribute('aria-expanded','false');
    button.parts['closest [data-cl-line]']=line;
    line.parts['[data-cl-slot]']=slot;
    return {line,button,slot};
  });
  section.parts['[data-cl-open]']=lines.map(entry=>entry.button);
  if(withForm){
    const blank=make('template');
    blank.content={firstElementChild:{cloneNode:deep=>{assert.equal(deep,true);return form();}}};
    section.parts['[data-cl-form]']=blank;
  }
  document.getElementById=id=>id==='custom-lines'?section:null;
  let next=0;
  vm.runInNewContext(source,{document,encodeURIComponent,
    setTimeout:(fn,ms)=>{next+=1;timers.set(next,{fn,ms});return next;},
    clearTimeout:id=>timers.delete(id),
    fetch:url=>new Promise((resolve,reject)=>sent.push({url,reject,answer:(body,ok=true)=>resolve({ok,json:()=>Promise.resolve(body)})})),
  });
  const tick=()=>{const due=[...timers.values()];timers.clear();due.forEach(timer=>{assert.equal(timer.ms,250);timer.fn();});};
  return {document,lines,sent,forms,tick,timers};
};

const flush=()=>new Promise(resolve=>setImmediate(resolve));
const of=(form,name)=>form.parts[name];
const type=(p,form,text)=>{of(form,'[data-cl-query]').value=text;of(form,'[data-cl-query]').fire('input');};
const found=(id,number,name)=>({item_id:id,kind:'part',label:number,number,name,image:null,also:null,unidentified:false});
const brick=found(5,'3001','Brick 2 x 4');
const bare=found(6,null,'Plate');

(async()=>{
  // Without the section, and for a viewer without the form, nothing happens.
  vm.runInNewContext(source,{document:{getElementById:()=>null}});
  assert.equal(page(false).lines[0].button.hidden,true);

  // Open, close with the focus back, one at a time.
  let p=page();
  const [first,second]=p.lines;
  assert.equal(first.button.hidden,false);
  first.button.click();
  assert.equal(first.slot.children[0],p.forms[0]);
  assert.equal(of(p.forms[0],'[name="line"]').value,'11');
  assert.equal(first.button.getAttribute('aria-expanded'),'true');
  assert.equal(p.document.activeElement,of(p.forms[0],'[data-cl-query]'));
  first.button.click();
  assert.equal(first.slot.children.length,0);
  assert.equal(first.button.getAttribute('aria-expanded'),'false');
  assert.equal(p.document.activeElement,first.button);
  first.button.click();
  second.button.click();
  assert.equal(first.slot.children.length,0);
  assert.equal(first.button.getAttribute('aria-expanded'),'false');
  assert.equal(second.slot.children[0],p.forms[2]);
  assert.equal(of(p.forms[2],'[name="line"]').value,'12');

  // An empty field asks nothing; typing waits for a pause; a late older answer is dropped.
  let form=p.forms[2];
  const results=of(form,'[data-cl-results]'),submit=of(form,'[type="submit"]'),colour=of(form,'[name="colour"]');
  assert.equal(submit.disabled,true);
  type(p,form,'   ');p.tick();
  assert.equal(p.sent.length,0);
  type(p,form,'30');type(p,form,'3001 & co');
  assert.equal(p.timers.size,1);
  p.tick();
  assert.equal(p.sent.length,1);
  assert.equal(p.sent[0].url,'/manage/add/search?type=part&q=3001%20%26%20co&sort=number');
  type(p,form,'3001');p.tick();
  p.sent[1].answer({items:[brick,bare],count:2});await flush();
  p.sent[0].answer({items:[found(9,'9999','Old')],count:1});await flush();
  assert.deepEqual(results.children.map(node=>node.textContent),['3001 · Brick 2 x 4','No number · Plate']);

  // The choice; a part needs a colour; typing clears the choice.
  results.children[0].click();
  assert.equal(String(of(form,'[name="item"]').value),'5');
  assert.equal(of(form,'[data-cl-choice]').textContent,'Chosen: 3001 · Brick 2 x 4');
  assert.equal(results.hidden,true);
  assert.equal(submit.disabled,true);
  colour.value='4';colour.fire('change');
  assert.equal(submit.disabled,false);
  type(p,form,'3002');
  assert.equal(of(form,'[name="item"]').value,'');
  assert.equal(of(form,'[data-cl-choice]').hidden,true);
  assert.equal(submit.disabled,true);
  assert.equal(of(form,'[data-cl-query]').fire('keydown',{key:'Enter'}).prevented,true);

  // A minifigure asks again at once and needs no colour; the form is sent once.
  const [part,figure]=of(form,'[name="kind"]');
  part.checked=false;figure.checked=true;colour.value='';figure.fire('change');
  assert.equal(of(form,'[data-cl-colour]').hidden,true);
  assert.equal(colour.disabled,true);
  assert.equal(colour.required,false);
  assert.match(p.sent.at(-1).url,/type=minifigure&q=3002/);
  p.sent.at(-1).answer({items:Array.from({length:25},(_,i)=>found(i+1,'fig'+i,'Figure')),count:25});await flush();
  assert.equal(results.children.length,20);
  results.children[0].click();
  assert.equal(submit.disabled,false);
  assert.equal(form.fire('submit').prevented,false);
  assert.equal(submit.disabled,true);
  assert.equal(form.fire('submit').prevented,true);

  // No result, and a failed search in both of its ways.
  p=page();p.lines[0].button.click();form=p.forms[0];
  const message=of(form,'[data-cl-message]');
  type(p,form,'zz');p.tick();p.sent[0].answer({items:[],count:0});await flush();
  assert.equal(message.textContent,'No part found.');
  assert.equal(message.hidden,false);
  type(p,form,'zzz');
  assert.equal(message.hidden,true);
  p.tick();p.sent[1].reject(new Error('offline'));await flush();
  assert.equal(message.textContent,'The search did not work. Try again.');
  type(p,form,'zzzz');p.tick();p.sent[2].answer({error:'Catalogue is not available'},false);await flush();
  assert.equal(message.textContent,'The search did not work. Try again.');
  const kinds=of(form,'[name="kind"]');
  kinds[0].checked=false;kinds[1].checked=true;kinds[1].fire('change');
  p.sent[3].answer({items:[],count:0});await flush();
  assert.equal(message.textContent,'No minifigure found.');

  // Hostile names stay text (writing markup throws in this mock).
  const hostile='<img src=x onerror=1>';
  type(p,form,'x');p.tick();p.sent[4].answer({items:[found(3,hostile,hostile)],count:1});await flush();
  const button=of(form,'[data-cl-results]').children[0];
  assert.equal(button.textContent,hostile+' · '+hostile);
  button.click();
  assert.equal(of(form,'[data-cl-choice]').textContent,'Chosen: '+hostile+' · '+hostile);

  // An answer that comes after the form was closed changes nothing.
  type(p,form,'late');p.tick();
  p.lines[0].button.click();
  p.sent[5].answer({items:[brick],count:1});await flush();
  assert.equal(of(form,'[data-cl-results]').children.length,0);
})().catch(error=>{console.error(error);process.exitCode=1;});
