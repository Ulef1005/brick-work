const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class FormDataMock {
  constructor(){this.values={};}
  set(k,v){this.values[k]=v;}
  append(k,v){this.values[k]=v;}
}
const sandbox={FormData:FormDataMock,document:{createElement:tag=>({tagName:tag.toUpperCase(),textContent:'',className:''})},fetch:null};
vm.runInNewContext(fs.readFileSync('static/web/toni/widths.js','utf8'),sandbox);
vm.runInNewContext(fs.readFileSync('static/web/toni/bw-request.js','utf8'),sandbox);
const {BrickRequest,BrickWidths}=sandbox;
const {RequestError,el,send,read,say}=BrickRequest;

let calls=[];
// A reply with the given body text; json() fails on text that is not JSON, as in a browser.
const reply=(status,body,extra={})=>{
  sandbox.fetch=async(url,options)=>{
    calls.push({url,options});
    return {status,ok:status>=200&&status<300,redirected:false,url,json:async()=>JSON.parse(body),text:async()=>body,...extra};
  };
};
const reject=error=>{sandbox.fetch=async()=>{throw error;};};
const failure=async promise=>{
  let caught=null;
  try{await promise;}catch(error){caught=error;}
  assert.ok(caught,'the request must fail');
  return caught;
};
const requestFailure=async(promise,kind,status)=>{
  const error=await failure(promise);
  assert.ok(error instanceof RequestError);assert.equal(error.name,'RequestError');
  assert.equal(error.kind,kind);assert.equal(error.status,status);
  return error;
};

(async()=>{
  let error;
  // No connection.
  reject(new TypeError('Failed to fetch'));
  error=await requestFailure(send('/x',{}),'offline',null);
  assert.equal(error.task,null);assert.equal(error.message,'');
  assert.equal(say(error,'read'),'No connection. Try again.');
  error=await requestFailure(send('/x',{},{task:'repeat'}),'offline',null);
  assert.equal(error.task,'repeat');
  assert.equal(say(error),'No connection. It is not certain whether this was saved.');
  error=await requestFailure(send('/x',{},{fallback:'add'}),'offline',null);
  assert.equal(error.task,'add');

  // A 5xx body is never shown.
  reply(500,'<html>secret</html>');
  error=await requestFailure(send('/x',{}),'server',500);
  assert.equal(error.message,'');assert.ok(!say(error).includes('secret'));
  assert.equal(say(error,'add-undo'),'Something went wrong on the server. It is not certain whether this was undone. Press Undo again.');

  // A successful reply that is not readable.
  reply(200,'<html>page</html>');
  await requestFailure(send('/x',{}),'server',200);
  await requestFailure(read('/x'),'server',200);

  // 4xx with and without words from the server.
  reply(404,'{}');
  error=await requestFailure(send('/x',{}),'refused',404);
  assert.equal(say(error,'once'),'The server did not accept this. Reload the page and try again.');
  reply(400,JSON.stringify({error:'Choose a colour'}));
  error=await requestFailure(send('/x',{}),'said',400);
  assert.equal(say(error,'add'),'Choose a colour');
  reply(422,JSON.stringify({message:'Too many'}));
  error=await requestFailure(send('/x',{}),'said',422);
  assert.equal(error.message,'Too many');

  // An abort passes through unchanged.
  const abort=new Error('aborted');abort.name='AbortError';
  reject(abort);
  assert.equal(await failure(send('/x',{})),abort);
  assert.equal(await failure(read('/x')),abort);
  assert.equal(say(abort,'once'),'');

  // JSON body.
  calls=[];reply(200,JSON.stringify({saved:true}));
  const data={name:'Brick'},signal={};
  const result=await send('/save',data,{csrf:'secret',signal,headers:{'X-Test':'yes'}});
  assert.equal(result.saved,true);
  assert.equal(calls[0].url,'/save');assert.equal(calls[0].options.method,'POST');assert.equal(calls[0].options.signal,signal);
  assert.deepEqual(JSON.parse(calls[0].options.body),{name:'Brick',csrf_token:'secret'});
  assert.equal('csrf_token' in data,false);
  assert.equal(calls[0].options.headers['Content-Type'],'application/json');
  assert.equal(calls[0].options.headers['X-Test'],'yes');

  // Multipart body.
  const form=new FormDataMock();form.set('name','Plate');
  await send('/upload',form,{csrf:'secret'});
  assert.equal(calls[1].options.body,form);assert.equal(form.values.csrf_token,'secret');assert.equal(form.values.name,'Plate');
  assert.equal(Object.keys(calls[1].options.headers).some(name=>name.toLowerCase()==='content-type'),false);

  // Reading.
  calls=[];reply(200,'<p>Rows</p>');
  assert.equal(await read('/rows',{as:'text',cache:'no-store'}),'<p>Rows</p>');
  assert.equal(calls[0].options.cache,'no-store');assert.equal(calls[0].options.method,'GET');
  reply(200,JSON.stringify({count:3}));
  assert.equal((await read('/count')).count,3);

  // A redirect to the login page.
  reply(200,'{}',{redirected:true,url:'/login?next=/x'});
  await requestFailure(send('/x',{}),'server',200);
  await requestFailure(read('/x',{as:'text'}),'server',200);

  // Blank words from the server are no words, and the reply's other fields stay readable.
  reply(400,'{"error":"   ","unresolved":["a"]}');
  error=await requestFailure(send('/x',{}),'refused',400);
  assert.equal(say(error,'once'),'The server did not accept this. Reload the page and try again.');assert.equal(error.data.unresolved.length,1);

  // A refusal that asks to confirm leads to that page of this site, and is still thrown with the server's words.
  const gone=[];
  const asks=async confirm=>{
    reply(403,JSON.stringify({error:'Confirm first',confirm}));
    const refused=await requestFailure(send('/x',{}),'said',403);
    assert.equal(refused.message,'Confirm first');
  };
  await asks('/manage/confirm?reason=token-undo');   // no URL and no location in the sandbox
  sandbox.URL=URL;
  await asks('/manage/confirm?reason=token-undo');   // no location
  sandbox.location={href:'https://bricks.test/brick/manage/tokens',origin:'https://bricks.test',assign:url=>gone.push(url)};
  await asks('/manage/confirm?reason=token-undo');
  await asks('/brick/manage/confirm?next=%2Fx');
  assert.deepEqual(gone,['https://bricks.test/manage/confirm?reason=token-undo','https://bricks.test/brick/manage/confirm?next=%2Fx']);
  gone.length=0;
  for(const bad of ['https://other.test/manage/confirm','//other.test/manage/confirm','/manage/tokens','javascript:alert(1)//manage/confirm','http://[bad/manage/confirm',7,null,['/manage/confirm']])await asks(bad);
  assert.deepEqual(gone,[]);
  delete sandbox.location;delete sandbox.URL;

  // Errors that are not from a request.
  const broken=say(new TypeError('x'),'repeat');
  assert.ok(broken.startsWith('Something went wrong.'));assert.ok(!broken.includes('x'));
  assert.equal(say(new Error('Choose a colour'),'once'),'Choose a colour');

  // Named widths.
  assert.deepEqual({...BrickWidths},{phoneOnly:'(max-width: 767px)',tabletUp:'(min-width: 768px)',figuresOpen:'(min-width: 701px)',instructionsPhone:'(max-width: 700px)',
   panelOverlay:'(max-width: 1023px)',panelOverlayFine:'(max-width: 1023.98px)',desktop:'(min-width: 1024px)'});

  // The element builder.
  assert.equal(el('p',undefined).textContent,'');
  const note=el('p','Hi','note');
  assert.equal(note.textContent,'Hi');assert.equal(note.className,'note');

  console.log('Shared request runtime passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
