/* Runtime checks for bw-site-builds.js (with real bw-request.js) and data-fixed in bw-own-model.js (#1974). */
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');

class Node {
  constructor(tag='div'){
    this.tagName=tag;
    this.listeners={};
    this.capture={};
    this.dataset={};
    this.attributes={};
    this.textContent='';
    this.value='';
    this.href='';
    this.hidden=false;
    this.disabled=false;
    this.readOnly=false;
    this.files=[];
    this.children=[];
    this.selectorMap={};
    this.parentBuild=null;
    this.opened=0;
    this.closed=0;
    this.focused=0;
  }
  addEventListener(type,fn,capture){
    (this.listeners[type]||(this.listeners[type]=[])).push(fn);
    this.capture[type]=this.capture[type]||capture===true;
  }
  fire(type,event={}){
    const ev=Object.assign({target:this,preventDefault(){this.defaultPrevented=true;},stopImmediatePropagation(){this.stopped=true;}},event);
    for(const fn of this.listeners[type]||[]){
      const out=fn(ev);
      if(ev.stopped)return out;
      if(out!==undefined)return out;
    }
    return undefined;
  }
  setAttribute(k,v){this.attributes[k]=String(v);}
  getAttribute(k){return Object.prototype.hasOwnProperty.call(this.attributes,k)?this.attributes[k]:null;}
  removeAttribute(k){delete this.attributes[k];}
  replaceChildren(...nodes){this.children=nodes;}
  showModal(){this.opened+=1;}
  close(){this.closed+=1;this.fire('close');}
  click(){}
  closest(sel){return sel==='[data-bm-build]'?this.parentBuild:null;}
  querySelector(sel){return this.selectorMap[sel]||null;}
  focus(){this.focused+=1;}
}

class FormDataMock {
  constructor(){this.values={};}
  append(k,v){this.values[k]=v;}
}

const makeRow=({page,name,builder})=>{
  const row=new Node('div');
  Object.assign(row.dataset,{page,name,builder});
  const button=new Node('button');
  button.textContent='Load in 3D';
  button.parentBuild=row;
  const line=new Node('span');
  line.textContent='Studio file for a 3D model';
  const box=new Node('p');
  box.hidden=true;
  row.selectorMap={
    '[data-bm-site-load]':button,
    '[data-bm-site-refusal]':box,
    '.bm-site-line':line,
  };
  return {row,button,line,box};
};

const sitePage=({copy='',href='http://x/set?tab=1',rows=[]}={})=>{
  const nodes={},requests=[];
  const $=id=>nodes[id]||(nodes[id]=new Node());
  const sheet=$('bw-site-load');
  Object.assign(sheet.dataset,{csrf:'csrf-123',loadUrl:'/models/site-load',copy});
  const submit=$('bw-site-load-go');
  submit.textContent='Load in 3D';
  const assigned=[],reloaded=[];
  const location={
    href,
    pathname:new URL(href).pathname,
    search:new URL(href).search,
    hash:'',
    assign(url){assigned.push(url);},
    reload(){reloaded.push(location.hash);},
  };
  const buttons=rows.map(r=>r.button);
  const document={
    getElementById:$,
    addEventListener(){},
    querySelectorAll:sel=>sel==='[data-bm-site-load]'?buttons:[],
    createElement:tag=>new Node(tag),
    createTextNode:text=>({textContent:text}),
  };
  const fetch=(url,init)=>new Promise((resolve,reject)=>requests.push({url,init,resolve,reject}));
  const window={location};
  const context={document,window,FormData:FormDataMock,URL,fetch};
  vm.runInNewContext(fs.readFileSync('static/web/toni/bw-request.js','utf8'),context);
  vm.runInNewContext(fs.readFileSync('static/web/toni/bw-site-builds.js','utf8'),context);
  const tap=()=>{
    const ev={target:sheet,defaultPrevented:false,stopped:false,preventDefault(){this.defaultPrevented=true;},stopImmediatePropagation(){this.stopped=true;}};
    for(const fn of sheet.listeners.click||[])fn(ev);
    return ev.stopped;
  };
  const escape=()=>{
    const ev={target:sheet,defaultPrevented:false,preventDefault(){this.defaultPrevented=true;}};
    for(const fn of sheet.listeners.cancel||[])fn(ev);
    return ev.defaultPrevented;
  };
  return {$,sheet,submit,requests,assigned,reloaded,location,tap,escape};
};

const jsonReply=(status,body)=>({status,redirected:false,url:'',async json(){return body;},async text(){return JSON.stringify(body);}});
const flush=()=>new Promise(resolve=>setTimeout(resolve,0));

const ownPage=buttons=>{
  const nodes={},sent=[];
  const $=id=>nodes[id]||(nodes[id]=new Node());
  Object.assign($('bw-own-add').dataset,{csrf:'own-token',readUrl:'/read',notAModel:'Wrong kind.',tooLarge:'Too large.',addUrl:'/models',copy:''});
  $('bw-own-add-submit').disabled=true;
  const document={
    getElementById:$,
    addEventListener(){},
    querySelectorAll:sel=>sel==='[data-bm-own-edit]'?buttons:[],
    createElement:tag=>new Node(tag),
    createTextNode:text=>({textContent:text}),
  };
  const window={
    location:{hash:'',href:'http://x/set',pathname:'/set',search:'',assign(){},reload(){}},
    BrickRequest:{
      send:(url,form,options)=>new Promise((resolve,reject)=>sent.push({url,form,options,resolve,reject})),
      say:error=>error.message,
    },
  };
  vm.runInNewContext(fs.readFileSync('static/web/toni/bw-own-model.js','utf8'),{document,window,FormData:FormDataMock,URL});
  return {$,sent};
};

(async()=>{
  const SITE='https://www.backoftheboxbuilds.com';

  // Without #bw-site-load the script does nothing.
  vm.runInNewContext(fs.readFileSync('static/web/toni/bw-site-builds.js','utf8'),{
    document:{getElementById:()=>null,querySelectorAll:()=>[]},
    window:{},
  });

  // Click fills name, builder (and "builder not stated") and page link of the right row and opens the sheet.
  {
    const a=makeRow({page:`${SITE}/builds/alpha`,name:'Alpha Castle',builder:'Ada'});
    const b=makeRow({page:`${SITE}/builds/beta`,name:'Beta Bridge',builder:''});
    const p=sitePage({rows:[a,b]});

    a.button.fire('click');
    assert.equal(p.sheet.opened,1);
    assert.equal(p.$('bw-site-load-name').textContent,'Alpha Castle');
    assert.equal(p.$('bw-site-load-by').textContent,', built by Ada.');
    assert.equal(p.$('bw-site-load-page').href,`${SITE}/builds/alpha`);

    // Cancel closes and restores focus to the opening button.
    p.$('bw-site-load-cancel').fire('click');
    assert.equal(p.sheet.closed,1);
    assert.equal(a.button.focused,1);

    // Second row without builder says "builder not stated."
    b.button.fire('click');
    assert.equal(p.sheet.opened,2);
    assert.equal(p.$('bw-site-load-name').textContent,'Beta Bridge');
    assert.equal(p.$('bw-site-load-by').textContent,', builder not stated.');
    assert.equal(p.$('bw-site-load-page').href,`${SITE}/builds/beta`);

    // Close button also closes and restores focus.
    p.$('bw-site-load-close').fire('click');
    assert.equal(p.sheet.closed,2);
    assert.equal(b.button.focused,1);
  }

  // Load sends exactly page + csrf_token when there is no copy, and page + copy + csrf_token when there is one.
  {
    const r=makeRow({page:`${SITE}/builds/no-copy`,name:'No Copy Build',builder:'Ada'});
    const p=sitePage({copy:'',rows:[r]});
    r.button.fire('click');
    p.submit.fire('click');
    assert.equal(p.requests.length,1);
    assert.equal(p.requests[0].url,'/models/site-load');
    assert.equal(p.requests[0].init.method,'POST');
    assert.deepEqual(Object.keys(p.requests[0].init.body.values).sort(),['csrf_token','page']);
    assert.equal(p.requests[0].init.body.values.page,`${SITE}/builds/no-copy`);
    assert.equal(p.requests[0].init.body.values.csrf_token,'csrf-123');
    p.requests[0].resolve(jsonReply(200,{url:'/collection/item/set/7213-1#bm-others-title'}));
    await flush();
    assert.deepEqual(p.assigned,['http://x/collection/item/set/7213-1#bm-others-title']);
    // After success nothing can be sent again.
    assert.equal(p.submit.disabled,true);
    assert.equal(p.$('bw-site-load-cancel').disabled,true);
    assert.equal(p.$('bw-site-load-close').disabled,true);
    assert.equal(p.submit.getAttribute('aria-busy'),'true');
    p.submit.fire('click');
    assert.equal(p.requests.length,1);
  }

  // With copy set, sends copy too; while running, buttons off, aria-busy, Escape prevented, backdrop tap stopped, second press ignored; same-page URL reloads.
  {
    const r=makeRow({page:`${SITE}/builds/with-copy`,name:'Copy Build',builder:'Bea'});
    const p=sitePage({copy:'42',href:'http://x/set?tab=1',rows:[r]});
    assert.equal(p.sheet.capture.click,true);
    assert.equal(p.tap(),false);
    assert.equal(p.escape(),false);

    r.button.fire('click');
    p.submit.fire('click');
    assert.deepEqual(Object.keys(p.requests[0].init.body.values).sort(),['copy','csrf_token','page']);
    assert.equal(p.requests[0].init.body.values.copy,'42');

    // Busy state guards.
    assert.equal(p.submit.disabled,true);
    assert.equal(p.$('bw-site-load-cancel').disabled,true);
    assert.equal(p.$('bw-site-load-close').disabled,true);
    assert.equal(p.submit.getAttribute('aria-busy'),'true');
    assert.equal(p.submit.textContent,'Loading…');
    assert.equal(p.escape(),true);
    assert.equal(p.tap(),true);
    p.$('bw-site-load-cancel').fire('click');
    p.$('bw-site-load-close').fire('click');
    assert.equal(p.sheet.closed,0);
    p.submit.fire('click');
    assert.equal(p.requests.length,1);

    // Same pathname and search reloads with the new hash and stays locked.
    p.requests[0].resolve(jsonReply(200,{url:'/set?tab=1#bm-others-title'}));
    await flush();
    assert.equal(p.assigned.length,0);
    assert.deepEqual(p.reloaded,['#bm-others-title']);
    assert.equal(p.submit.disabled,true);
    p.submit.fire('click');
    assert.equal(p.requests.length,1);
  }

  // A sheet that the browser closes while the request runs opens again, and the refusal still reaches its row.
  {
    const r=makeRow({page:`${SITE}/builds/forced`,name:'Forced Build',builder:'Ada'});
    const p=sitePage({rows:[r]});
    r.button.fire('click');
    p.submit.fire('click');
    p.sheet.close();
    assert.equal(p.sheet.opened,2);
    assert.equal(p.submit.disabled,true);
    p.requests[0].resolve(jsonReply(409,{error:'The Studio file is locked.'}));
    await flush();
    assert.equal(p.sheet.opened,2);
    assert.equal(p.sheet.closed,2);
    assert.equal(r.box.textContent,'The Studio file is locked.');
    assert.equal(p.submit.disabled,false);
  }

  // A refusal closes the sheet, shows its text in the row, hides the row's button, focuses the box, and leaves other rows alone.
  {
    const a=makeRow({page:`${SITE}/builds/locked`,name:'Locked Build',builder:'Ada'});
    const b=makeRow({page:`${SITE}/builds/other`,name:'Other Build',builder:'Cora'});
    const p=sitePage({rows:[a,b]});
    a.button.fire('click');
    p.submit.fire('click');
    p.requests[0].resolve(jsonReply(409,{error:'The Studio file is locked.'}));
    await flush();

    assert.equal(p.sheet.closed,1);
    assert.equal(a.line.hidden,true);
    assert.equal(a.box.hidden,false);
    assert.equal(a.box.textContent,'The Studio file is locked.');
    assert.equal(a.button.hidden,true);
    assert.equal(a.box.focused,1);

    // Sheet is unlocked again.
    assert.equal(p.submit.disabled,false);
    assert.equal(p.$('bw-site-load-cancel').disabled,false);
    assert.equal(p.$('bw-site-load-close').disabled,false);
    assert.equal(p.submit.getAttribute('aria-busy'),null);
    assert.equal(p.submit.textContent,'Load in 3D');
    assert.equal(p.tap(),false);
    assert.equal(p.escape(),false);

    // The other row is untouched and can still be loaded.
    assert.equal(b.line.hidden,false);
    assert.equal(b.box.hidden,true);
    assert.equal(b.box.textContent,'');
    assert.equal(b.button.hidden,false);
    assert.equal(b.button.textContent,'Load in 3D');
    b.button.fire('click');
    assert.equal(p.$('bw-site-load-name').textContent,'Other Build');
    assert.equal(p.$('bw-site-load-page').href,`${SITE}/builds/other`);
    p.submit.fire('click');
    assert.equal(p.requests.length,2);
    assert.equal(p.requests[1].init.body.values.page,`${SITE}/builds/other`);
  }

  // data.retry, offline, and server show "Try again", focus the button, reopen the sheet, and clear the old text on retry.
  for(const [label,reply,expectedText] of [
    ['data.retry',r=>r.resolve(jsonReply(429,{error:'Busy right now.',retry:true})),'Busy right now.'],
    ['offline',r=>r.reject(new Error('network down')),'No connection. Try again.'],
    ['server',r=>r.resolve(jsonReply(500,{error:'ignored'})),'Something went wrong on the server. Try again.'],
  ]){
    const a=makeRow({page:`${SITE}/builds/${label}`,name:'Retry Build',builder:'Dan'});
    const p=sitePage({rows:[a]});
    a.button.fire('click');
    p.submit.fire('click');
    reply(p.requests[0]);
    await flush();

    assert.equal(p.sheet.closed,1,label);
    assert.equal(a.line.hidden,true,label);
    assert.equal(a.box.hidden,false,label);
    assert.equal(a.box.textContent,expectedText,label);
    assert.equal(a.button.hidden,false,label);
    assert.equal(a.button.textContent,'Try again',label);
    assert.equal(a.button.getAttribute('aria-label'),'Try again: Retry Build',label);
    assert.equal(a.button.focused,1,label);

    // Click Try again to reopen, then Load again to clear the old text and send a new request.
    a.button.fire('click');
    assert.equal(p.sheet.opened,2,label);
    p.submit.fire('click');
    assert.equal(a.box.textContent,'',label);
    assert.equal(a.box.hidden,true,label);
    assert.equal(a.line.hidden,false,label);
    assert.equal(p.requests.length,2,label);
    p.requests[1].resolve(jsonReply(200,{url:'/done'}));
    await flush();
    assert.deepEqual(p.assigned,['http://x/done'],label);
  }

  // bw-own-model.js: data-fixed makes builder and link read-only and omits them from the sent form; normal edit after it sends them and is not read-only.
  {
    const fixedBtn=new Node('button');
    Object.assign(fixedBtn.dataset,{
      editUrl:'/models/1/edit',
      removeUrl:'/models/1/remove',
      name:'Site Model',
      builder:'Original Builder',
      licence:'CC BY',
      link:`${SITE}/builds/site-model`,
      fixed:'1',
    });
    const normalBtn=new Node('button');
    Object.assign(normalBtn.dataset,{
      editUrl:'/models/2/edit',
      removeUrl:'/models/2/remove',
      name:'My Model',
      builder:'My Builder',
      licence:'MIT',
      link:'https://example.org/model',
    });
    const {$,sent}=ownPage([fixedBtn,normalBtn]);

    fixedBtn.fire('click');
    assert.equal($('bw-own-edit-name').value,'Site Model');
    assert.equal($('bw-own-edit-builder').value,'Original Builder');
    assert.equal($('bw-own-edit-licence').value,'CC BY');
    assert.equal($('bw-own-edit-link').value,`${SITE}/builds/site-model`);
    assert.equal($('bw-own-edit-builder').readOnly,true);
    assert.equal($('bw-own-edit-link').readOnly,true);
    assert.equal($('bw-own-edit-name').readOnly,false);
    assert.equal($('bw-own-edit-licence').readOnly,false);

    $('bw-own-edit-name').value='Renamed Site Model';
    $('bw-own-edit-licence').value='CC BY-NC';
    const fixedSave=$('bw-own-edit-form').fire('submit');
    assert.equal(sent.length,1);
    assert.equal(sent[0].url,'/models/1/edit');
    assert.deepEqual(Object.keys(sent[0].form.values).sort(),['licence','name']);
    assert.equal(sent[0].form.values.name,'Renamed Site Model');
    assert.equal(sent[0].form.values.licence,'CC BY-NC');
    assert.equal('builder' in sent[0].form.values,false);
    assert.equal('link' in sent[0].form.values,false);
    sent[0].reject(new Error('Stop.'));
    await fixedSave;

    // Close the fixed sheet, then open a non-fixed model.
    $('bw-own-edit-close').fire('click');
    assert.equal($('bw-own-edit-builder').readOnly,false);
    assert.equal($('bw-own-edit-link').readOnly,false);

    normalBtn.fire('click');
    assert.equal($('bw-own-edit-builder').readOnly,false);
    assert.equal($('bw-own-edit-link').readOnly,false);
    const normalSave=$('bw-own-edit-form').fire('submit');
    assert.equal(sent.length,2);
    assert.equal(sent[1].url,'/models/2/edit');
    assert.deepEqual(Object.keys(sent[1].form.values).sort(),['builder','licence','link','name']);
    assert.equal(sent[1].form.values.name,'My Model');
    assert.equal(sent[1].form.values.builder,'My Builder');
    assert.equal(sent[1].form.values.licence,'MIT');
    assert.equal(sent[1].form.values.link,'https://example.org/model');
    sent[1].reject(new Error('Stop.'));
    await normalSave;
  }

  console.log('Site builds runtime passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
