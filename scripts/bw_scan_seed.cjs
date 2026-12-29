/* Local session-storage seeds for the Scan tab screenshot states (frames 258-260, #2005).
   Contains invented rows only and makes no network requests: pending rows intercept /review locally
   so captures never contact Brickset or any other host. */
'use strict';

const path = require('node:path');

const STORAGE_KEY = 'bw-add-scan';

const baseState = rows => ({
 where: 'owned',
 condition: 'new',
 completeness: 'sealed',
 reviewedCodes: [],
 rows,
});

const SEEDS = Object.freeze({
 'b258-scan-before-first': baseState([]),
 'b259-scan-list': baseState([
  {
   code: '0000000991021',
   number: '99102-1',
   item_id: null,
   name: 'Fishing Cutter',
   theme: 'Harbour',
   year: 2024,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: null,
   owned: 0,
   unknown: false,
   pending: false,
   notice: '',
  },
  {
   code: '0000000991038',
   number: null,
   item_id: null,
   name: '',
   theme: '',
   year: null,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: null,
   owned: 0,
   unknown: false,
   pending: true,
   notice: '',
  },
  {
   code: '0000000991120',
   number: '99112-1',
   item_id: null,
   name: 'Mountain Outpost',
   theme: 'Highlands',
   year: 2025,
   picture: null,
   quantity: 2,
   condition: 'new',
   completeness: 'sealed',
   problem: null,
   owned: 0,
   unknown: false,
   pending: false,
   notice: 'Scanned again, now 2',
  },
  {
   code: '0000000991014',
   number: '99101-1',
   item_id: null,
   name: 'Harbour Lighthouse',
   theme: 'Harbour',
   year: 2023,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: null,
   owned: 1,
   unknown: false,
   pending: false,
   notice: '',
  },
  {
   code: '0000000991908',
   number: '99190-1',
   item_id: null,
   name: 'Canal House',
   theme: 'Town',
   year: 2026,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: null,
   owned: 0,
   unknown: true,
   pending: false,
   notice: '',
  },
 ]),
 'b260-scan-finds-nothing': baseState([
  {
   code: '0000000992011',
   number: null,
   item_id: null,
   name: '',
   theme: '',
   year: null,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: {
    state: 'none',
    reason: 'No set found.',
    sets: [],
   },
   owned: 0,
   unknown: false,
   pending: false,
   notice: '',
  },
  {
   code: '0000000992028',
   number: null,
   item_id: null,
   name: '',
   theme: '',
   year: null,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: {
    state: 'several',
    reason: 'Barcode matches more than one set.',
    sets: [
     {number: '99104-1', name: 'Village Bakery', image: null},
     {number: '99105-1', name: 'River Mill', image: null},
    ],
   },
   owned: 0,
   unknown: false,
   pending: false,
   notice: '',
  },
  {
   code: '000000099203',
   number: null,
   item_id: null,
   name: '',
   theme: '',
   year: null,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: {
    state: 'check',
    reason: 'Not a full barcode.',
    sets: [],
   },
   owned: 0,
   unknown: false,
   pending: false,
   notice: '',
  },
  {
   code: '0000000992042',
   number: null,
   item_id: null,
   name: '',
   theme: '',
   year: null,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: {
    state: 'unreachable',
    reason: 'Brickset did not answer.',
    sets: [],
   },
   owned: 0,
   unknown: false,
   pending: false,
   notice: '',
  },
  {
   code: '0000000992059',
   number: null,
   item_id: null,
   name: '',
   theme: '',
   year: null,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: {
    state: 'key',
    reason: 'No Brickset key.',
    sets: [],
   },
   owned: 0,
   unknown: false,
   pending: false,
   notice: '',
  },
  {
   code: '0000000992066',
   number: null,
   item_id: null,
   name: '',
   theme: '',
   year: null,
   picture: null,
   quantity: 1,
   condition: 'new',
   completeness: 'sealed',
   problem: {
    state: 'limit',
    reason: "Brickset's daily limit is used up.",
    sets: [],
   },
   owned: 0,
   unknown: false,
   pending: false,
   notice: '',
  },
 ]),
});

const stateNameFor = job => {
 if (job?.state && Object.prototype.hasOwnProperty.call(SEEDS, job.state)) return job.state;
 if (typeof job?.out === 'string') {
  const folder = path.basename(path.dirname(job.out));
  if (Object.prototype.hasOwnProperty.call(SEEDS, folder)) return folder;
 }
 return null;
};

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
