'use strict';
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const source = ['widths.js', 'bw-request.js', 'bw-figures.js'].map(name => fs.readFileSync(require('path').join(__dirname, '../static/web/toni', name), 'utf8')).join('');
(async () => {
  for (const desktop of [true, false]) {
    const rule = {};
    vm.runInNewContext(source, {document:{querySelector:()=>rule,addEventListener:()=>{}}, window:{matchMedia:q=>{assert.equal(q,'(min-width: 701px)'); return {matches:desktop};}}});
    assert.equal(rule.open, desktop);
  }
  let click, fail=false, unreadable=false, offline=false, broken=false, sent;
  const status={textContent:''}, scope={querySelector:()=>status,setAttribute:(k,v)=>scope[k]=v};
  const root={dataset:{csrf:'synthetic'}};
  const button={dataset:{bfFetch:'[1,2]',refreshUrl:'/planning/action/refresh'}, textContent:'Fetch 2 prices',disabled:false,
    closest:s=>s==='[data-bf-root]'?root:scope};
  vm.runInNewContext(source, {document:{querySelector:()=>null,addEventListener:(name,fn)=>click=fn}, fetch:async (url,options)=>{
    sent=JSON.parse(options.body); assert.equal(url,button.dataset.refreshUrl);
    if(offline)throw new TypeError('Failed to fetch');
    if(broken)return {ok:false,status:500,text:async()=>'<h1>Internal Server Error</h1>',json:async()=>JSON.parse('<h1>')};
    return {ok:!fail,status:fail?400:200,json:async()=>{if(unreadable)throw new Error('Unreadable response');return {message:'Price source unavailable'};}};
  }});
  const event={target:{closest:()=>button}};
  await click(event);
  assert.equal(sent.csrf_token,'synthetic'); assert.equal(sent.items.length,2);
  assert.equal(scope['aria-busy'],'false'); assert.equal(button.disabled,true); assert.match(status.textContent,/queued/);
  button.disabled=false; fail=true;
  await click(event);
  assert.equal(button.disabled,false); assert.equal(button.textContent,'Retry'); assert.match(status.textContent,/unavailable/);
  unreadable=true; await click(event);
  assert.equal(button.disabled,false); assert.equal(status.textContent,'The server did not accept this. Reload the page and try again.');
  // #1786, #1792: plain words on failure, and the button works again.
  const uncertain=' It is not certain whether this was saved. Check in a new tab; what you typed stays here.';
  fail=false; await click(event);
  assert.equal(button.disabled,false); assert.equal(status.textContent,'Something went wrong on the server.'+uncertain);
  unreadable=false; broken=true; await click(event);
  assert.equal(button.disabled,false); assert.equal(status.textContent,'Something went wrong on the server.'+uncertain);
  broken=false; offline=true; await click(event);
  assert.equal(button.disabled,false); assert.equal(button.textContent,'Retry'); assert.equal(scope['aria-busy'],'false');
  assert.equal(status.textContent,'No connection.'+uncertain);
  console.log('Figures disclosure, loading, success, retry, unreadable response, server error and offline passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
