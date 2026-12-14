/* Render one picture of the converted 3D model with model_shots.html (headless Chrome over CDP, no Playwright); used by set_picture.py.

    node render_shot.cjs CHROME GLB OUT.png CONFIG_JSON THREE_FOLDER

CONFIG_JSON is one `shoot()` config of model_shots.html, e.g. {"w":2400,"h":1800,"dist":1.0,"lines":0.3}. THREE_FOLDER is a three.js 0.181.2 package folder (node_modules/three). */
const fs=require('node:fs'),path=require('node:path'),http=require('node:http');
const {launch}=require('../../../scripts/chrome_launch.cjs');
const [chrome,glb,out,cfgJson,THREE]=process.argv.slice(2);
const HERE=__dirname;
const types={'.js':'text/javascript','.html':'text/html'};
const srv=http.createServer((q,r)=>{let p=decodeURIComponent(q.url.split('?')[0]);let f=p==='/model.glb'?glb:p.startsWith('/three/')?path.join(THREE,p.slice(7)):path.join(HERE,p);
 try{const buf=fs.readFileSync(f);r.writeHead(200,{'content-type':types[path.extname(f)]||'application/octet-stream'});r.end(buf);}catch{r.writeHead(404);r.end();}}).listen(0);
(async()=>{
 const b=await launch(chrome,{extraArgs:['--use-angle=metal','--ignore-gpu-blocklist','--enable-unsafe-swiftshader']});
 const t=await (await fetch(`http://127.0.0.1:${b.port}/json/list`)).json();
 const s=new WebSocket(t.find(x=>x.type==='page').webSocketDebuggerUrl);await new Promise(r=>s.addEventListener('open',r));
 let id=0;const pend=new Map();s.addEventListener('message',e=>{const d=JSON.parse(e.data);if(pend.has(d.id)){const{resolve,reject}=pend.get(d.id);pend.delete(d.id);d.error?reject(new Error(JSON.stringify(d.error))):resolve(d.result);}else if(d.method==='Runtime.consoleAPICalled'||d.method==='Runtime.exceptionThrown')console.log('PAGE',JSON.stringify(d.params).slice(0,300));});
 const call=(m,p={})=>new Promise((resolve,reject)=>{const n=++id;pend.set(n,{resolve,reject});s.send(JSON.stringify({id:n,method:m,params:p}));});
 const ev=async x=>{const r=await call('Runtime.evaluate',{expression:x,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw new Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
 await call('Runtime.enable');await call('Page.navigate',{url:`http://127.0.0.1:${srv.address().port}/model_shots.html`});
 for(let i=0;i<600&&!(await ev('!!window.ready'));i++)await new Promise(r=>setTimeout(r,100));
 const cfg=JSON.parse(cfgJson);
 const d=await ev(`(()=>{const r=shoot(${JSON.stringify(cfg)});return document.getElementById('cv').toDataURL('image/png')})()`);
 fs.writeFileSync(out,Buffer.from(d.split(',')[1],'base64'));console.log('ok');
 await b.stop();srv.close();process.exit(0);
})().catch(e=>{console.error(e);process.exit(2)});
