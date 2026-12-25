const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');

class Node {
  constructor(){this.listeners={};this.capture={};this.dataset={};this.textContent='';this.value='';this.hidden=false;this.disabled=false;this.files=[];this.children=[];}
  addEventListener(type,fn,capture){this.listeners[type]=fn;this.capture[type]=capture===true;}
  fire(type){return this.listeners[type]({preventDefault(){}});}
  replaceChildren(...nodes){this.children=nodes;}
  showModal(){}
  close(){}
  click(){}
  querySelector(){return null;}
  focus(){}
}
class FormDataMock {
  constructor(){this.values={};}
  append(k,v){this.values[k]=v;}
}

const page=()=>{
  const nodes={},sent=[];
  const $=id=>nodes[id]||(nodes[id]=new Node());
  Object.assign($('bw-own-add').dataset,{csrf:'token',readUrl:'/read',notAModel:'Wrong kind.',tooLarge:'Too large.',addUrl:'/models',copy:''});
  $('bw-own-add-submit').disabled=true;
  const document={getElementById:$,addEventListener(){},querySelectorAll:()=>[],createElement:()=>new Node(),createTextNode:text=>({textContent:text})};
  const window={location:{hash:'',href:'http://x/set',pathname:'/set',search:'',assign(){},reload(){}},BrickRequest:{
    send:(url,form)=>new Promise((resolve,reject)=>sent.push({url,form,resolve,reject})),
    say:error=>error.message,
  }};
  vm.runInNewContext(fs.readFileSync('static/web/toni/bw-own-model.js','utf8'),{document,window,FormData:FormDataMock,URL});
  const choose=(name,size=100)=>{
    $('bw-own-file').files=[{name,size,slice:()=>({})}];
    return $('bw-own-file').fire('change');
  };
  return {$,sent,choose};
};
const found=name=>({name,pieces:214,steps:12,matched:212});

(async()=>{
  // An earlier answer does not win over a later choice.
  let {$,sent,choose}=page();
  const first=choose('first.ldr'),second=choose('second.ldr');
  sent[1].resolve(found('Second'));await second;
  sent[0].resolve(found('First'));await first;
  assert.equal($('bw-own-name').value,'Second');
  assert.equal($('bw-own-file-line').textContent,'second.ldr · 1 KB');
  assert.equal($('bw-own-matched').textContent,'212 of 214');
  assert.equal($('bw-own-add-submit').disabled,false);

  // A double click sends once.
  const one=$('bw-own-add-form').fire('submit');
  $('bw-own-add-form').fire('submit');
  assert.equal(sent.length,3);assert.equal(sent[2].url,'/models');
  assert.equal($('bw-own-add-submit').disabled,true);
  sent[2].resolve({url:'/set'});await one;

  // A refusal keeps Add model off.
  ({$,sent,choose}=page());
  const refused=choose('bad.ldr');
  sent[0].reject(new Error('First sentence. Second sentence.'));await refused;
  assert.equal($('bw-own-add-submit').disabled,true);
  assert.equal($('bw-own-refusal').hidden,false);
  assert.equal($('bw-own-refusal').children[0].textContent,'First sentence.');
  assert.equal($('bw-own-refusal').children[1].textContent,' Second sentence.');
  $('bw-own-add-form').fire('submit');
  assert.equal(sent.length,1);

  // The wrong ending and a file over the limit are refused here, also after a good file.
  ({$,sent,choose}=page());
  const good=choose('good.ldr');sent[0].resolve(found('Good'));await good;
  for(const [name,size,words] of [['notes.txt',10,'Wrong kind.'],['big.io',5*1024*1024+1,'Too large.']]){
    await choose(name,size);
    assert.equal(sent.length,1);
    assert.equal($('bw-own-refusal').children[0].textContent,words);
    assert.equal($('bw-own-add-submit').disabled,true);
  }

  // A tap beside the sheet does not reach the page's own handler while a request runs.
  ({$,sent,choose}=page());
  const ready=choose('ok.ldr');sent[0].resolve(found('Ok'));await ready;
  const tap=()=>{let stopped=false;$('bw-own-add').listeners.click({target:$('bw-own-add'),stopImmediatePropagation(){stopped=true;}});return stopped;};
  assert.equal($('bw-own-add').capture.click,true);   // before the page's handler on the same dialog
  assert.equal(tap(),false);
  const saving=$('bw-own-add-form').fire('submit');
  assert.equal(tap(),true);
  sent[1].reject(new Error('No.'));await saving;
  assert.equal(tap(),false);
  assert.equal($('bw-own-add-submit').disabled,false);

  console.log('Own model runtime passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
