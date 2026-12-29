/* Local session-storage seeds for the Scan tab screenshot states (frames 258-261, #2005, #2006).
   Contains invented rows only and makes no network requests: pending rows intercept /review locally
   so captures never contact Brickset or any other host. */
'use strict';

const STORAGE_KEY = 'bw-add-scan';

const baseState = rows => ({
 where: 'owned',
 condition: 'new',
 completeness: 'sealed',
 reviewed: null,
 rows,
});

const row = fields => ({
 code: '', number: null, item_id: null, name: '', theme: '', year: null, picture: null, quantity: 1, condition: 'new',
 completeness: 'sealed', problem: null, owned: 0, unknown: false, pending: false, notice: '', ...fields,
});
const problem = (code, state, sets = []) => row({code, problem: {state, reason: '', sets}});

// The invented sets and codes of the approved frames 259 and 260, newest scan first. A code stands once in a list, so 260 uses three.
const SEEDS = Object.freeze({
 'b258-scan-before-first': baseState([]),
 'b259-scan-list': baseState([
  row({code: '5702017153261', pending: true}),
  row({code: '99102-1', number: '99102-1', name: 'Fishing Cutter', theme: 'Harbour', year: 2012, quantity: 2, notice: 'Scanned again, now 2'}),
  row({code: '99112-1', number: '99112-1', name: 'Mountain Outpost', theme: 'Frontier', year: 2019}),
  row({code: '99101-1', number: '99101-1', name: 'Harbour Lighthouse', theme: 'Harbour', year: 2009, owned: 1, condition: 'used', completeness: 'complete'}),
  row({code: '99190-1', number: '99190-1', name: 'Canal House', theme: 'Harbour', year: 2024, unknown: true}),
 ]),
 'b260-scan-finds-nothing': baseState([
  problem('4006381333931', 'none'),
  problem('5702017153261', 'several', [
   {number: '99103-1', name: 'Coastal Rescue Base', image: null},
   {number: '99106-1', name: 'Fire Brigade Tower', image: null},
  ]),
  problem('5702017153278', 'unreachable'),
  problem('5702017153285', 'limit'),
 ]),
 // Frame 261: the state's script shows the camera a drawn barcode, a second copy of the first set.
 'b261-scan-camera': baseState([
  row({code: '5702017153261', number: '99110-1', name: 'Dragon Keep Gatehouse', theme: 'Dragon Keep', year: 2003}),
  row({code: '99112-1', number: '99112-1', name: 'Mountain Outpost', theme: 'Frontier', year: 2019}),
 ]),
});

const stateNameFor = job => (Object.prototype.hasOwnProperty.call(SEEDS, job?.state) ? job.state : null);

const seedScriptFor = job => {
 const name = stateNameFor(job);
 if (!name) return null;
 let origin = '';
 try { origin = new URL(job.url).origin; } catch (_) { return null; }
 const data = SEEDS[name];
 const hasPending = data.rows.some(row => row.pending === true);
 const parts = [
  `if(location.origin===${JSON.stringify(origin)}){`,
  `try{sessionStorage.setItem(${JSON.stringify(STORAGE_KEY)},${JSON.stringify(JSON.stringify(data))});}catch(e){}`,
 ];
 if (hasPending) {
  parts.push(
   "const origFetch=window.fetch?.bind(window);if(origFetch){window.fetch=(url,opts)=>String(url?.url||url||'').split('?')[0].endsWith('/review')?new Promise(()=>{}):origFetch(url,opts);}"
  );
 }
 parts.push('}');
 return `(()=>{${parts.join('')}})()`;
};

module.exports = {STORAGE_KEY, SEEDS, stateNameFor, seedScriptFor};
