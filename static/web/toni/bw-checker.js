(() => {
  'use strict';
  const nowrapTail = window.BrickFormatting.nowrapTail;
  const clone = value => JSON.parse(JSON.stringify(value));
  // #1463: in a by-section session every section of a line is a step of its own (token `p:<id>@<key>`, its own quantity, missing and damaged); the lists,
  // the progress and the history count these steps. Other sessions see the rows as they are.
  function stepRows(state) {
    const secs = state.session?.sections;
    if (!secs || !Object.keys(secs).length) return state.rows;
    const out = [];
    for (const r of state.rows) {
      const steps = Object.keys(secs).filter(t => t.split('@')[0] === r.token);
      if (!steps.length) { out.push(r); continue; }
      for (const t of steps) out.push({...r, token: t, line: r.token, quantity: secs[t].q, missing: secs[t].missing || 0, damaged: secs[t].damaged || 0});
    }
    return out;
  }
  function progress(state) {
    const counts = {found:0, missing:0, skipped:0, remaining:0};
    // #222: a missing-only run counts the parts it walks, as the server's progress does.
    const walked = state.session?.scope === 'missing' ? new Set(state.session.members || state.session.order) : null;
    for (const r of stepRows(state).filter(r => r.kind !== 'spare' && (!walked || walked.has(r.token)))) {
      const answer = state.session ? state.session.answers[r.token] : (r.checked || r.missing > 0 || (state.copy?.checked_by && !state.figure) ? 'answered' : undefined);   // no session: the marks the copy already has (Edit parts, a Rebrickable pull; a pull's label counts every line of the set's list, #489, never a figure's component parts)
      if (!answer) counts.remaining++;
      else if (answer === 'skipped') counts.skipped++;
      else if (r.missing > 0) counts.missing++;
      else counts.found++;
    }
    return counts;
  }
  // The top block's numbers (R3-02): the pieces of the answered lines of the pieces of all lines, and the lines found, missing and still to check. A
  // line is a part line, or a figure line; only part lines have pieces. The same lines as progress().
  // #1822: a row's quantity leaves out its lent pieces (`lent`), and state.lent holds the pieces of the lines lent completely, which are no rows.
  // Lent pieces need no answer, so they count as done: found + missing + lent = total. A missing-only walk leaves both out.
  function summary(state) {
    const counts = progress(state), answers = state.session?.answers || {};
    const marked = r => state.session ? answers[r.token] === 'answered' : (r.checked || r.missing > 0 || (!!state.copy?.checked_by && !state.figure));
    const walked = state.session?.scope === 'missing' ? new Set(state.session.members || state.session.order) : null;
    let pieces = 0, total = 0, lent = walked ? 0 : state.lent || 0;
    const lentLines = new Set();
    for (const r of stepRows(state)) {
      if (r.kind !== 'part' || (walked && !walked.has(r.token))) continue;
      total += r.quantity || 0;
      if (marked(r)) pieces += r.quantity || 0;
      const line = r.line || r.token;   // the sections of one line share its lent pieces
      if (!walked && r.lent && !lentLines.has(line)) { lentLines.add(line); lent += r.lent; }
    }
    return {...counts, pieces: pieces + lent, total: total + lent, ...(lent ? {lent} : {}), lines: counts.found + counts.missing + counts.skipped + counts.remaining, figures: state.rows.some(r => r.kind === 'figure')};
  }
  // #1824: the pieces of a finished check: found (damaged ones are among them), missing, and still to check on the lines left open. `damaged` counts the
  // answered lines only, as `found` does.
  function endCounts(state) {
    const answers = state.session?.answers || {}, sum = {found:0, damaged:0, missing:0, open:0};
    for (const r of stepRows(state)) {
      if (r.kind !== 'part') continue;
      const missing = r.missing || 0, answered = answers[r.token] === 'answered';
      sum.missing += missing; if (answered) sum.damaged += r.damaged || 0;
      sum[answered ? 'found' : 'open'] += Math.max(0, (r.quantity || 0) - missing);
    }
    return sum;
  }
  const partName = r => (r.name || '').trim() || r.item_no || 'Unidentified part';
  // #1824: "8 in the set · 4 lent to Highway Diner · Copy 1" for a line lent in part; '' for any other. The destinations are those of the page load: when
  // the line's lent count changed since, only the count is named.
  function lentNote(state, r) {
    if (!(r.lent > 0) || r.quantity == null) return '';
    const to = (state.lent_lines || []).filter(l => l.token === r.token), known = to.reduce((n, l) => n + l.quantity, 0) === r.lent;
    return [(r.quantity + r.lent) + ' in the set', ...(known ? to.map(l => l.quantity + ' lent to ' + l.to + (l.to_copy ? ' · ' + l.to_copy : '')) : [r.lent + ' lent'])].join(' · ');
  }
  // One cell per line, found first, then missing, then still to check; a long list is grouped so the strip stays a strip (375 parts never become 375 cells,
  // 900 lines never become 900). A cell that holds several lines is still to check when any of them is, else missing when any is.
  const CELL_CAP = 240;
  function cells(counts, cap = CELL_CAP) {
    const todo = counts.skipped + counts.remaining, lines = counts.found + counts.missing + todo, per = Math.max(1, Math.ceil(lines / cap));
    const marks = [...Array(counts.found).fill('f'), ...Array(counts.missing).fill('m'), ...Array(todo).fill('u')], result = [];
    for (let i = 0; i < marks.length; i += per) {
      const group = marks.slice(i, i + per);
      result.push(group.includes('u') ? 'u' : group.includes('m') ? 'm' : 'f');
    }
    return {marks: result, per, lines};
  }
  // The spare pass walks in the order chosen at start; the server is authoritative
  // and replaces this optimistic order with its own once the save returns.
  function spareOrder(state, s) {
    const position = new Map(state.rows.map((r, i) => [r.token, i]));
    const spare = state.rows.filter(r => r.kind === 'spare' && !s.order.includes(r.token));
    const text = (a, b) => a < b ? -1 : a > b ? 1 : 0;
    const mode = s.sort || 'inventory';
    spare.sort((a, b) => mode === 'group' && a.group_order != null && b.group_order != null ? a.group_order - b.group_order
      : mode === 'largest' && a.largest_order != null && b.largest_order != null ? a.largest_order - b.largest_order
      : mode === 'largest' || mode === 'group' ? ((b.quantity || 0) - (a.quantity || 0)) || text(a.token, b.token)
      : mode === 'colour' ? text(a.color_name || 'Unknown colour', b.color_name || 'Unknown colour') || text(a.item_no, b.item_no)
      : position.get(a.token) - position.get(b.token));
    return spare.map(r => r.token);
  }
  // #1682: in a missing-only session need[token] holds the pieces the run walks and before[token] those already found.
  function missNeed(state, tok) {
    const s = state.session;
    return s?.scope === 'missing' && s.need && Object.hasOwn(s.need, tok) && s.need[tok] != null ? s.need[tok] : null;
  }
  function missGap(state, tok) {
    const s = state.session;
    return s?.scope === 'missing' && !s.sections?.[tok] && s.gap && Object.hasOwn(s.gap, tok) && s.gap[tok] != null ? s.gap[tok] : null;
  }
  function stepNeedOf(state, r, tok) {
    const n = missNeed(state, tok);
    if (n !== null) return n;
    const sec = state.session?.sections?.[tok];
    return sec ? sec.q : r?.quantity ?? null;
  }
  function apply(state, payload) {
    const s = state.session, step = payload.token, sec = step && s.sections?.[step];
    const line = sec ? step.split('@')[0] : step, r = state.rows.find(r => r.token === line);
    if (['answer','found_one','set_count'].includes(payload.action)) {
      const offset = payload.action !== 'found_one' && missNeed(state, step) !== null ? (s.before?.[step] || 0) : 0;   // #1682: missing-only answers count within need
      if (sec) {
        // #1463: a by-section step updates its section first, then shifts the line's missing count by the section's delta.
        const found = payload.action === 'found_one' ? sec.q - (sec.missing || 0) + 1 : offset + payload.found;
        const oldMissing = sec.missing || 0;
        sec.missing = Math.max(0, Math.min(sec.q, sec.q - found));
        r.missing = Math.max(0, (r.missing || 0) + (sec.missing - oldMissing));
        r.checked = 1; s.answers[step] = 'answered';
        if ((sec.damaged || 0) > found) sec.damaged = Math.max(0, found);
      } else {
        let found;
        const need = missNeed(state, step), gap = missGap(state, step);
        if (gap !== null && (payload.action === 'found_one' || need !== null)) {
          const newGap = payload.action === 'found_one' ? Math.max(0, gap - 1) : need - payload.found;
          const oldMissing = r.missing || 0;
          let newMissing = Math.max(0, oldMissing + (newGap - gap));
          if (r.quantity !== null) newMissing = Math.min(newMissing, r.quantity);
          r.missing = newMissing; s.gap[step] = newGap;   // #1682: move missing by the change in stored gap; #1686: only missing is clamped
          found = r.quantity === null ? null : r.quantity - r.missing;
        } else {
          found = payload.action === 'found_one' ? r.quantity - (r.missing || 0) + 1 : payload.found;
          r.missing = r.quantity - found;
        }
        r.checked = 1; s.answers[r.token] = 'answered';
        if (found !== null && (r.damaged || 0) > found) r.damaged = Math.max(0, found);   // the server lowers damaged with found (#1575)
      }
      const missing = sec ? sec.missing : r.missing, mtok = sec ? step : r.token;   // #1463: Missing so far holds step tokens in a by-section session
      if (missing && !s.misses.includes(mtok)) s.misses = [mtok, ...s.misses];
      else if (!missing) s.misses = s.misses.filter(t => t !== mtok);   // found in full: the part leaves Missing so far (#383)
      if (payload.action === 'answer') s.cursor = Math.min(s.order.indexOf(step)+1, s.order.length);
    } else if (payload.action === 'set_damaged') {
      // #1575: damaged pieces are found pieces; the step is a line, or a section in a by-section session (its own damaged, from q minus missing)
      const found = sec ? sec.q - (sec.missing || 0) : r ? (r.quantity || 0) - (r.missing || 0) : 0;
      const damaged = Math.max(0, Math.min(Math.max(0, found), Number(payload.damaged) || 0));
      if (sec) sec.damaged = damaged; else if (r) r.damaged = damaged;
    } else if (payload.action === 'recheck') {
      // #214: walk the skipped parts (or the named ones) in the part view; the server's order replaces this one once the save returns.
      // #1651: in a by-section session follow the session's current order, with unlisted steps trailing in stepRows order.
      const steps = stepRows(state);
      const walk = s.sections && Object.keys(s.sections).length ? (s.order || []) : null;
      const place = new Map(steps.map((x, i) => [x.token, (walk ? walk.length : 0) + i]));
      if (walk) walk.forEach((t, i) => place.set(t, i));
      const skipped = steps.filter(x => x.kind !== 'spare' && s.answers[x.token] === 'skipped').map(x => x.token);
      s.order = (payload.tokens || skipped).slice().sort((a, b) => place.get(a) - place.get(b)); s.cursor = 0; if (s.scope !== 'missing') s.scope = 'skipped';
    } else if (payload.action === 'skip') {
      s.answers[step] = 'skipped'; s.cursor = Math.min(s.order.indexOf(step)+1, s.order.length);
    } else if (payload.action === 'select') {
      if (!s.order.includes(step)) {
        s.order.push(step);
        if (s.scope === 'missing' && !sec && r) {   // #1686: a plain line joining a missing-only walk gets need and gap, as on the server
          s.need = s.need || {}; s.gap = s.gap || {};
          s.need[step] = r.missing || 0; s.gap[step] = r.missing || 0;
        }
      }
      s.cursor = s.order.indexOf(step);
    }
    else if (payload.action === 'back') s.cursor = Math.max(0, s.cursor-1);
    else if (payload.action === 'next') s.cursor = Math.min(s.order.length, s.cursor+1);
    else if (payload.action === 'spares') {
      s.spares = payload.include ? 'yes' : 'no';
      if (payload.include) s.order.push(...spareOrder(state, s));
    }
    else if (payload.action === 'finish') { s.finished = true; if (!state.figure) state.copy.set_checked = payload.checked; }
    return state;
  }
  function merge(state, result) {
    if (!result.partial) return result;
    const changed = new Map(result.rows.map(r => [r.token, r]));
    const labels = result.session?.section_labels || state.session?.section_labels;   // #1463: the labels never change within a session
    // #1824: `lent` and `lent_lines` are the server's of now. The reply holds the row of every line that still has lent pieces here, so a lent line
    // without one is lent completely (no row), and a line that is no longer named has its pieces back.
    const away = result.lent_lines && new Set(result.lent_lines.map(l => l.token));
    const rows = state.rows.filter(r => !away?.has(r.token) || changed.has(r.token)).map(r => {
      if (away && r.lent > 0 && !changed.has(r.token)) return {...r, quantity: r.quantity == null ? r.quantity : r.quantity + r.lent, lent: 0};
      return mergeRow(r, changed.get(r.token));
    });
    // #1824: a line that was lent completely when the page loaded has no row here; once it is back the reply brings it, and it joins at the end.
    const known = new Set(rows.map(r => r.token));
    // Its picture comes from the lent line the page had: the reply of a save has none.
    const pictures = new Map((state.lent_lines || []).map(l => [l.token, l.image]));
    rows.push(...result.rows.filter(r => !known.has(r.token)).map(r => r.image || !pictures.get(r.token) ? r : {...r, image: pictures.get(r.token)}));
    return {...state, copy:{...state.copy, ...result.copy}, session:result.session&&labels ? {...result.session, section_labels:labels} : result.session,
      rows, ...(result.lent != null ? {lent:result.lent} : {}), ...(away ? {lent_lines:result.lent_lines} : {})};
  }
  // #1822: a row that comes back without `lent` keeps the one it has. When its quantity changed too, the lent pieces are back in that quantity: lent is 0,
  // so they never count twice.
  function mergeRow(r, fresh) {
    const row = {...r, ...(fresh || {})};
    if (fresh && r.lent && fresh.lent == null) row.lent = row.quantity === r.quantity ? r.lent : 0;
    return row;
  }
  class Queue {
    constructor(storage, key, send, update) {
      this.storage=storage; this.key=key; this.send=send; this.update=update;
      this.items=JSON.parse(storage.getItem(key) || '[]'); this.running=false;
    }
    rekey(key) { this.key=key; this.items=JSON.parse(this.storage.getItem(key) || '[]'); }   // another check: its own unsent answers
    persist() { this.storage.setItem(this.key, JSON.stringify(this.items)); }
    add(payload) {
      this.items.push(payload);
      try { this.persist(); } catch (e) { this.items.pop(); throw e; }
      this.flush();
    }
    async flush() {
      if (this.running || !this.items.length) return;
      this.running=true;
      try {
        while (this.items.length) {
          const completed=this.items[0];
          const result = await this.send(completed);
          this.items.shift(); this.persist(); this.update(result, this.items.length, null, completed);
        }
      } catch (error) { this.update(null, this.items.length, error); }
      finally { this.running=false; }
    }
  }
  // `damaged` is null, or {open, found, now} while Damaged is open on the current line (#1627): 1 to 9 then count damaged pieces, D and Escape close it.
  function keyCommand(key, modified, active, quantity, damaged = null) {
    const k=key.toLowerCase();
    if(modified && k!=='z')return null;
    if(k==='z')return {action:'undo'};
    if(k==='arrowleft')return {action:'back'};
    if(k==='arrowright'||k==='enter')return {action:'next'};
    if(!active)return null;
    if(damaged?.open){
      if(/^[1-9]$/.test(k))return {action:'set_damaged',delta:Math.min(Number(k),damaged.found)-damaged.now};
      if(k==='escape'||k==='d')return {action:'toggle_damaged'};
    }
    if(k==='f')return quantity===null?null:{action:'answer',count:quantity};
    if(k==='m')return quantity===null?null:{action:'missing'};
    if(k==='s')return {action:'skip'};
    if(k==='d')return quantity===null?null:{action:'toggle_damaged'};
    if(/^[1-9]$/.test(k)&&quantity!==null)return {count:Math.min(Number(k),quantity)};
    return null;
  }
  // #1782: the end-of-check line of a set check: missing and damaged pieces, and whole minifigures missing; '' when the set has no gap.
  function gapLine(gap) {
    const parts = gap.parts || 0, damaged = gap.damaged || 0, figures = gap.figures || 0;
    const pieces = n => n + (n === 1 ? ' part' : ' parts'), minifigures = figures + (figures === 1 ? ' minifigure' : ' minifigures') + ' missing';
    if (figures && parts && !damaged) return pieces(parts) + ' and ' + minifigures;
    const clause = parts ? pieces(parts) + ' missing' + (damaged ? ', ' + damaged + ' damaged' : '') : damaged ? pieces(damaged) + ' damaged' : '';
    return [clause, figures ? minifigures : ''].filter(Boolean).join(' and ');
  }
  // #1795: how many steps Undo can take back: the server's list and the unsent queue. The start of a check counts only when it replaced an earlier check.
  function undoSteps(session, queued = []) {
    if (!session) return 0;
    const saved = Math.max(0, session.undo.length - (session.replaced ? 0 : 1));
    return Math.max(0, queued.reduce((n, p) => n + (p.action === 'undo' ? -1 : 1), saved));
  }
  // #1795: an unsent Undo takes back the start itself: the check it replaced comes back under its own id, so no answer may follow before the reply.
  const leaving = (session, queued) => !!session?.replaced && queued.some(p => p.action === 'undo') && undoSteps(session, queued) === 0;
  // #1795: Start over replaced a running check and nothing is answered since.
  const restarted = s => !!s && !s.finished && s.replaced === 'running' && !s.scope && !Object.keys(s.answers).length;
  // #1795: the count of the resume line, as the page renders it from the server's session.
  const entriesDone = state => Object.values(state.session.answers).filter(a => a === 'answered').length + ' of ' + state.session.order.length + ' entries done';
  // #1795: the line of a search without a match; '' when there is a match or no search.
  const noMatch = (text, count) => text && !count ? 'Nothing matches “' + text + '”.' : '';
  window.BrickChecker = {nowrapTail,progress, summary, endCounts,cells, apply, merge, Queue, keyCommand, spareOrder, stepNeed: stepNeedOf, missGap, gapLine, undoSteps, leaving, entriesDone, noMatch};
  function lists(root) {
    const search=root.querySelector('[data-search]') || root.querySelector('[data-check-search]'), filter=root.querySelector('[data-filter]'), sort=root.querySelector('[data-sort]') || root.querySelector('[data-check-sort]');
    const direction=root.querySelector('[data-check-order]');
    function update() {
      const container=root.querySelector('[data-list-rows]'), rows=[...container.querySelectorAll('[data-list-row]')];
      let count=0;
      const chooser=root.dataset.copyChooser!==undefined;
      const caption=root.querySelector('[data-sort-caption]');
      if(caption){
        const descending=direction?.value==='desc';
        caption.textContent=sort.value==='largest' ? (descending?'Smallest first':'Largest first') : (sort.value==='name'?'Name':'Number')+(descending?' · descending':'');
      }
      const group=row=>row.dataset.state==='progress'?0:row.dataset.checked==='true'?2:1;
      rows.sort((a,b) => (chooser ? group(a)-group(b) : 0) || (direction?.value==='desc' ? -1 : 1) * (sort.value === 'largest' ? Number(b.dataset.count)-Number(a.dataset.count) : (sort.value==='name' ? a.dataset.name.localeCompare(b.dataset.name) : a.dataset.number.localeCompare(b.dataset.number,undefined,{numeric:true})))).forEach(row => {
        row.hidden=!(row.dataset.name+' '+row.dataset.number).toLowerCase().includes(search.value.toLowerCase()) || (filter.value!=='all' && (filter.value==='unchecked' && row.dataset.checked!==undefined ? row.dataset.checked==='true' : filter.value!==row.dataset.state));
        if (!row.hidden) count++;
        const section=chooser ? root.querySelector(`[data-copy-section="${row.dataset.state}"]`) : null;
        (section?.querySelector('[data-section-rows]') || container).appendChild(row);
      });
      (root.querySelector('[data-result-count]') || root.querySelector('[data-check-count]')).textContent=window.BrickFormatting.resultCount(count);
      const none=root.querySelector('[data-no-match]');
      if(none){none.textContent=noMatch(search.value,count);none.hidden=!none.textContent;}
      root.querySelectorAll('[data-copy-section]').forEach(section=>{const shown=[...section.querySelectorAll('[data-list-row]')].filter(r=>!r.hidden).length;section.hidden=!shown;section.querySelector('[data-section-count]').textContent=shown;});
      const headline=root.querySelector('[data-choice-headline]');
      if(headline){
        const visible=rows.filter(row=>!row.hidden), progress=visible.filter(row=>row.dataset.state==='progress').length, unchecked=visible.filter(row=>row.dataset.state==='unchecked').length;
        headline.textContent=`${progress} ${progress===1?'check':'checks'} in progress, ${unchecked} ${unchecked===1?'set':'sets'} not checked`;
      }
      const chips=root.querySelector('[data-chips]'); chips.replaceChildren();
      // 4.9c w10 · the chooser has no filter chip row: its default filter is not a chip and "All copies" sits beside the Not checked heading (3b).
      // The section button is kit 3b; when that section is hidden (nothing unchecked), a fallback row keeps the control reachable.
      const allCopies=root.querySelector('[data-check-all-copies]'), fallback=root.querySelector('[data-check-all-fallback]');
      const sectionShown=!!allCopies&&!root.querySelector('[data-copy-section="unchecked"]')?.hidden;
      if(allCopies)allCopies.hidden=filter.value==='all'||!sectionShown;
      if(fallback)fallback.hidden=filter.value==='all'||sectionShown;
      for (const [field,active,label] of [[search,!!search.value,search.value],[filter,filter.value!=='all'&&!(chooser&&filter.value==='unchecked'),filter.selectedOptions[0].textContent]]) {
        if (!active) continue;
        const b=document.createElement('button'); b.textContent=label+' ×'; b.setAttribute('aria-label','Remove filter: '+label);
        b.onclick=()=>{field.value=field===search?'':'all';update();};chips.appendChild(b);
      }
    }
    [search,filter,sort,direction].filter(Boolean).forEach(field=>field.addEventListener('input',update));
    for(const selector of ['[data-check-all-copies]','[data-check-all-fallback]'])root.querySelector(selector)?.addEventListener('click',()=>{filter.value='all';update();});
    let opener;
    for(const [buttons,panel] of [['[data-check-filters]','[data-check-filter-panel]'],['[data-check-sort-open]','[data-check-sort-panel]']]) {
      root.querySelectorAll(buttons).forEach(button=>button.addEventListener('click',()=>{
        const target=root.querySelector(panel);target.hidden=!target.hidden;
        if(!target.hidden)root.querySelectorAll('[data-check-filter-panel], [data-check-sort-panel]').forEach(p=>{if(p!==target)p.hidden=true;});
        root.querySelectorAll(buttons).forEach(b=>b.setAttribute('aria-expanded',String(!target.hidden)));
        if(!target.hidden){opener=button;target.querySelector('select')?.focus();}else opener?.focus();
      }));
    }
    root.addEventListener('keydown',event=>{
      if(event.key==='Escape') {root.querySelectorAll('[data-check-filter-panel], [data-check-sort-panel]').forEach(p=>p.hidden=true);root.querySelectorAll('[data-check-filters], [data-check-sort-open]').forEach(b=>b.setAttribute('aria-expanded','false'));opener?.focus();}
      const filterPanel=root.querySelector('[data-check-filter-panel]');
      if(event.key==='Tab' && filterPanel && !filterPanel.hidden && window.matchMedia?.(window.BrickWidths.panelOverlay).matches) {
        const controls=[...filterPanel.querySelectorAll('button, select')].filter(n=>!n.disabled && n.getClientRects().length);
        const first=controls[0],last=controls[controls.length-1];
        if(event.shiftKey && document.activeElement===first){event.preventDefault();last?.focus();}
        else if(!event.shiftKey && document.activeElement===last){event.preventDefault();first?.focus();}
      }
      if(!/INPUT|SELECT|TEXTAREA/.test(event.target.tagName)) {
        if(event.key==='/'){event.preventDefault();search.focus();}
        if(event.key.toLowerCase()==='f')root.querySelector('[data-check-filters]')?.click();
      }
    });
    update();
  }
  const count = n => Number(n).toLocaleString('en');
  const make = (tag, text, cls) => window.BrickRequest.el(tag, text, cls);
  // The top block of the Set Inspector (R3-02): "142 of 375 parts", the lines found, missing and to check, and one cell per line.
  function renderTop(root, state) {
    const big = root.querySelector('[data-chk-big]');
    if (!big) return;
    const sum = summary(state), strip = root.querySelector('[data-progress]'), shape = cells(sum);
    // #1824: the head counts the parts that are asked for; the lent ones are named beside it.
    const lent = sum.lent || 0, asked = sum.total - lent;
    big.replaceChildren(make('span', count(sum.pieces - lent), 'chk-n'), make('span', ' of ' + count(asked) + (asked === 1 ? ' part' : ' parts')));
    const todo = sum.skipped + sum.remaining, legend = root.querySelector('[data-legend]');
    if (lent && state.session?.finished && !state.figure) {
      const end = endCounts(state), link = make('a', count(lent) + ' lent ›', 'chk-link chk-lent');
      link.href = root.dataset.lentUrl;
      legend.replaceChildren(make('span', count(end.found) + ' found' + (end.damaged ? ', ' + count(end.damaged) + ' of them damaged' : '')), make('span', count(end.missing) + ' missing'),
        ...(end.open ? [make('span', count(end.open) + ' to check')] : []), link);
    } else legend.replaceChildren(make('span', sum.found + (sum.found === 1 ? ' line found' : ' lines found')), make('span', sum.missing + ' missing'), make('span', todo + ' to check'),
      ...(lent ? [make('b', count(lent) + (lent === 1 ? ' part lent, not asked' : ' parts lent, not asked'))] : []),
      ...(state.session?.scope === 'missing' ? [make('span', 'missing parts only')] : []));
    const per = shape.per, noun = sum.figures ? 'line' : 'part line';
    root.querySelector('[data-chk-cells-label]').textContent = 'One cell per ' + (per > 1 ? per + ' ' + noun + 's' : noun) + ' · ' + sum.lines + (sum.lines === 1 ? ' line' : ' lines');
    strip.replaceChildren(...shape.marks.map(kind => make('i', undefined, kind)));
    strip.setAttribute('aria-label', sum.found + ' found · ' + sum.missing + ' missing · ' + sum.skipped + ' skipped · ' + sum.remaining + ' remaining');
    const tag = root.querySelector('[data-chk-tag]'), finished = state.session?.finished;
    if (tag && state.session) {
      tag.textContent = finished ? (state.copy.set_checked ? 'Set is checked' : 'Check finished') : state.session ? 'Check in progress' : 'Not checked';
      tag.className = 'tag' + (finished && state.copy.set_checked ? '' : ' dash');
    }
  }
  function mount(root) {
    let state=JSON.parse(root.querySelector('[data-check-state]').textContent);
    renderTop(root,state);
    if (!state.session) return;
    let running=root.dataset.checkStage==='running';
    let confirmed=clone(state);
    let mode='part', count=null, current=null, undoStates=[], slowTimer, savedTimer, damagedOpen=false;
    const stage=root.querySelector('[data-stage]'), history=root.querySelector('[data-history]'), body=root.querySelector('[data-check-body]'), status=root.querySelector('[data-save-status]'), retry=root.querySelector('[data-retry]'), saveUndo=root.querySelector('[data-save-undo]');
    const figureMode=!!state.figure;
    const keyOf=session=>'bw-checker:'+state.copy.id+(figureMode?':fig:'+state.figure.id:'')+':'+session.id;
    let storageKey=keyOf(state.session),stateKey=storageKey+':state';
    const {el,say,RequestError}=window.BrickRequest;
    const button=(label,action,token,primary=false)=>{const b=el('button',label,primary?'primary bw-primary':'');b.dataset.action=action;if(token)b.dataset.token=token;return b;};
    function image(r) {
      const tile=el('div',undefined,'check-picture');
      if (r.image) {const img=el('img');const full=root.dataset.imageUrl.replace(/\/0$/, '/'+r.image);img.src=full+'?w=320';img.srcset=full+'?w=320 320w, '+full+'?w=640 640w';img.sizes='160px';img.dataset.full=full;img.alt=r.name+(r.kind!=='figure'?' · '+r.color_name:'');tile.append(img);img.onerror=()=>{tile.replaceChildren(el('span','Image did not load'),button('Retry','image_retry',r.token));};}
      else tile.append(el('span',r.item_no,'mono'),el('span','No image'));
      return tile;
    }
    function colour(r) {
      const c=el('span',r.color_name,'check-colour');
      if(r.rgb){c.style.backgroundColor=r.rgb;c.style.color=r.ink;}return c;
    }
    function row(r, recovery=true, tok) {
      const sec=tok&&state.session.sections?.[tok];   // #1463: a by-section list shows one row per section step
      const n=el('div',undefined,'check-miss');n.append(image(r));const identity=el('div');
      if(r.kind!=='figure')identity.append(colour(r));identity.append(el('span',r.item_no,'mono'),el('p',nowrapTail(r.name)));
      if(sec)identity.append(el('span',labelOf(tok)));
      if(r.unresolved){const a=el('a','Unresolved · review in Tools & Admin');a.href=root.dataset.unresolvedUrl;identity.append(a);}
      if(r.kind==='spare')identity.append(el('span','Spare · optional'));
      n.append(identity,el('span',sec?(sec.missing||0)+' of '+sec.q+' missing':(r.missing||0)+' missing of '+(r.quantity??'Unknown'),'mono'));
      const b=button(recovery?'Found 1':'Review',recovery?'found_one':'select',sec?tok:r.token);
      const mg=missGap(state,sec?tok:r.token);
      b.disabled=recovery && (mg!==null ? !(mg>0) : (!((sec?sec.missing:r.missing)>0) || r.quantity===null));n.append(b);return n;
    }
    const btn=(label,action,token,cls)=>{const b=el('button',label,cls);b.type='button';b.dataset.action=action;if(token)b.dataset.token=token;return b;};
    // #1795: Undo is offered only with a step to take back (made on this page, on the server or in the device queue)
    let lostUndo=false;   // #1792: an Undo whose reply was lost is still queued: Undo pressed again sends that one, never a second
    const canUndo=()=>lostUndo||undoStates.length>0||undoSteps(confirmed.session,queue.items)>0;
    const undoButton=(label,cls)=>canUndo()?[cls?btn(label,'undo',null,cls):button(label,'undo')]:[];
    const showDone=()=>{const done=root.querySelector('[data-entries-done]');if(done&&state.session)done.textContent=entriesDone(state);};
    // a name block, a tile, a missing card and a found row of the frame (R3-02): the part's own colour fills the name block, white or ink, whichever reads
    const paint=(n,r)=>{if(r.rgb&&r.kind!=='figure'){n.style.backgroundColor=r.rgb;if(r.ink)n.style.color=r.ink;}else n.className+=' chk-plain';};
    function pic(r,size) {
      const wrap=el('div',undefined,'chk-pic '+size),tile=el('div',undefined,'tile');wrap.append(tile);
      if(r.image){const img=el('img'),full=root.dataset.imageUrl.replace(/\/0$/,'/'+r.image);img.src=full+'?w=320';img.srcset=full+'?w=320 320w, '+full+'?w=640 640w';img.sizes='(max-width:767px) 100vw, 400px';img.dataset.full=full;img.alt=partName(r)+(r.kind!=='figure'&&r.color_name?' · '+r.color_name:'');tile.append(img);
        img.onerror=()=>{tile.replaceChildren(el('span','Image did not load','chk-alt'),btn('Retry','image_retry',r.token,'chk-link'));};}
      else tile.append(el('span',r.kind==='figure'?'Figure picture':'Part picture','chk-alt'));
      return wrap;
    }
    const nameBlock=(r,extra)=>{const n=el('div',undefined,'chk-mname');paint(n,r);n.append(el('div',nowrapTail((r.name||'').trim()||r.item_no),'chk-mn1'));
      const line=el('div',undefined,'chk-mn2');if(r.kind!=='figure')line.append(el('span',r.color_name+' · '));line.append(el('span',r.item_no,'mono'));if(extra)line.append(el('span',extra));n.append(line);return n;};
    function missCard(r) {
      const need=missNeed(state,r.token)!==null?stepNeed(r,r.token):r.quantity;   // #1682: missing-only counts within need
      const card=el('div',undefined,'card chk-miss'),n=nameBlock(r,' · need '+(need??'?')),step=el('div',undefined,'step'),gap=r.missing||0;
      n.append(el('div',gap+' missing','chk-mn3'));
      // The stepper counts what was found (#649, Ulf: it says "found"): need 1 with 1 missing reads "0 found"; + is one more found (one fewer
      // missing), − one fewer found, from 0 to the need. The line above keeps "n missing". `delta` stays a change of the missing count.
      const sg=missGap(state,r.token),stepGap=sg!==null?sg:gap;
      const found=need===null?null:Math.max(0,need-stepGap);
      const less=el('button','−'),more=el('button','+'),mid=el('span',found===null?'?':String(found),'chk-found-n');mid.append(el('small',' found','chk-found-word'));   // the space keeps "3 found" one phrase for copy and screen readers
      for(const [b,delta,label] of [[less,1,'One fewer found'],[more,-1,'One more found']]){b.type='button';b.dataset.action='set_count';b.dataset.token=r.token;b.dataset.delta=String(delta);b.setAttribute('aria-label',label+', '+r.color_name+' '+r.item_no);}
      less.disabled=need===null||stepGap>=need;more.disabled=need===null||stepGap<=0;
      const bl=el('b'),br=el('b');bl.append(less);br.append(more);step.append(bl,mid,br);
      card.append(pic(r,'chk-sm96'),n,step);return card;
    }
    function foundRow(r) {
      const n=el('div',undefined,'chk-found-row'),text=el('div',undefined,'chk-ft'),sub=el('div',undefined,'chk-fs');
      if(r.kind!=='figure')sub.append(el('span',r.color_name+' · '));sub.append(el('span',r.item_no,'mono'));
      if(r.lent>0){const whole=r.line?state.rows.find(x=>x.token===r.line):r;sub.append(el('span',' · '+((whole?.quantity||0)+r.lent)+' in the set · '+r.lent+' lent'));}   // #1824
      if(r.damaged>0)sub.append(el('span',' · '+r.damaged+' damaged'));   // #1575: a found line says how many of its pieces are damaged
      text.append(el('div',nowrapTail((r.name||'').trim()||r.item_no),'chk-fn'),sub);n.append(pic(r,'chk-sm44'),text,el('span',(r.quantity??'?')+' of '+(r.quantity??'?'),'mono chk-of'));return n;
    }
    // #1824: a line of the lists at the end (frame 208): the part, its colour and number, where it is lent to, and its count at the right.
    function endRow(r,right,to) {
      const n=el('div',undefined,'chk-found-row'),text=el('div',undefined,'chk-ft'),sub=el('div',undefined,'chk-fs');
      if(r.color_name)sub.append(el('span',r.color_name+(r.item_no?' · ':'')));
      if(r.item_no)sub.append(el('span',r.item_no,'mono'));
      if(to)sub.append(el('span',(r.color_name||r.item_no?' · ':'')+'to '+to));
      text.append(el('div',nowrapTail(partName(r)),'chk-fn'),sub);n.append(pic(r,'chk-sm44'),text,el('span',right,'mono chk-of'));return n;
    }
    const pieces=n=>n+(n===1?' part':' parts');
    function endList(box,title,rows,of,right,to) {
      if(!rows.length)return;
      box.append(el('h3',title+' · '+pieces(rows.reduce((n,r)=>n+of(r),0)),'lbl chk-gl'));rows.forEach(r=>box.append(endRow(r,right(r),to?.(r))));
    }
    const lentList=(box,rows)=>endList(box,'Lent',rows,r=>r.quantity,r=>r.quantity+' lent',r=>r.to);
    function endLists() {
      const box=el('div',undefined,'bp-chk b-prime'),gaps=el('div'),away=el('div'),parts=state.rows.filter(r=>r.kind==='part');box.dataset.checkEnd='';
      for(const [title,field] of [['Missing','missing'],['Damaged','damaged']])endList(gaps,title,parts.filter(r=>r[field]>0),r=>r[field],r=>r[field]+' of '+(r.quantity??'?')+' '+field);
      lentList(away,state.lent_lines);
      const link=el('a','Show lent parts in the copy ›','chk-link chk-lent');link.href=root.dataset.lentUrl;away.append(link);
      box.append(...(gaps.children.length?[gaps]:[]),away);return box;      // side by side on a wide screen
    }
    // "Checked so far": the lines with a missing count first, as larger cards with a stepper so the count stays editable (O10b), then the found lines, newest first.
    const RECENT=4;let allChecked=false;   // the frame draws the last four answers; the rest is one button away
    function fillHistory() {
      history.replaceChildren();const s=state.session;if(!s)return;
      // The answered lines, the one answered last first. A line a narrowed walk (missing only, skipped) left out of `order` has no place in it: it follows the others.
      const byToken=new Map(stepRows(state).map(r=>[r.token,r])),place=t=>s.order.indexOf(t);
      const walked=s.scope==='missing'?new Set(s.members||s.order):null,keys=Object.keys(s.answers),seq=t=>keys.indexOf(t);
      const answered=keys.filter(t=>s.answers[t]==='answered'&&(!walked||walked.has(t))).sort((a,b)=>(place(a)<0)!==(place(b)<0)?(place(a)<0?1:-1):place(a)<0?seq(b)-seq(a):place(b)-place(a)).map(t=>byToken.get(t)).filter(r=>r&&r.kind!=='spare');
      const shown=allChecked?answered:answered.slice(0,RECENT);
      const misses=shown.filter(r=>(r.missing||0)>0),found=shown.filter(r=>!(r.missing>0)),older=answered.filter(r=>(r.missing||0)>0&&!shown.includes(r)).length;
      const wrap=el('div',undefined,'bp-chk b-prime chk-hist'),head=el('div',undefined,'chk-hhead');head.append(el('h2','Checked so far','lbl'),el('span','newest first','chk-note12'));wrap.append(head);
      if(!answered.length)wrap.append(el('p','Nothing checked yet.','chk-note12'));
      if(misses.length){wrap.append(el('h3','Missing · larger, so the count stays editable','lbl chk-gl'));misses.forEach(r=>wrap.append(missCard(r)));}
      if(found.length){wrap.append(el('h3','Found','lbl chk-gl chk-gl2'));found.forEach(r=>wrap.append(foundRow(r)));}
      // every line with parts missing stays one button away, so no missing count is out of reach
      if(answered.length>shown.length)wrap.append(btn('Show all '+answered.length+' checked lines'+(older?' · '+older+' more with missing parts':''),'show_found',null,'chk-link chk-more'));
      // #1824: a line lent completely is no row of the check, so the stepping never meets it; it is named here once
      const stepless=walked?[]:(state.lent_lines||[]).filter(l=>!state.rows.some(r=>r.token===l.token));
      if(stepless.length){const box=el('div');box.dataset.lentStepless='';lentList(box,stepless);box.append(el('p','No step in the check. It shows in the list at the end.','chk-note12'));wrap.append(box);}
      history.append(wrap);
    }
    // #1575: the pieces found of a step and its damaged count; a step is a line, or a section (token p:<id>@<key>) in a by-section session
    const stepRow=(tok)=>state.rows.find(x=>x.token===tok)||state.rows.find(x=>String(tok).startsWith(x.token+'@'));
    const stepFound=(r,tok)=>{const sec=state.session.sections?.[tok];return sec?Math.max(0,sec.q-(sec.missing||0)):Math.max(0,(r.quantity||0)-(r.missing||0));};
    const stepDamaged=(r,tok)=>{const sec=state.session.sections?.[tok];return (sec?sec.damaged:r.damaged)||0;};
    const stepNeed=(r,tok)=>stepNeedOf(state,r,tok);
    // #1463: section labels and the section steps of a line (a by-section session only)
    const labelOf=tok=>state.session.section_labels?.[tok]||'';
    const secTokens=line=>Object.keys(state.session.sections||{}).filter(t=>t.split('@')[0]===line);
    const joinAnd=parts=>parts.length<2?parts.join(''):parts.slice(0,-1).join(', ')+' and '+parts[parts.length-1];
    const skippedRows=()=>stepRows(state).filter(r=>r.kind!=='spare'&&state.session.answers[r.token]==='skipped');
    // #214: the end of a check is three steps, 1 Skipped, 2 Missing, 3 Save; the current one is marked, an earlier one is done.
    function steps(active) {
      const nav=el('ol',undefined,'check-steps');nav.setAttribute('aria-label','Steps to finish');
      [['Skipped · '+skippedRows().length],['Missing · '+state.session.misses.length],['Save']].forEach(([label],i)=>{
        const n=i+1,li=el('li',undefined,'check-step');li.dataset.state=n<active?'done':n===active?'current':'next';
        if(n===active)li.setAttribute('aria-current','step');
        li.append(el('span',String(n),'check-step-n'),el('span',label));nav.append(li);
      });
      return nav;
    }
    function skippedRow(r) {
      const n=el('div',undefined,'check-miss');n.append(image(r));const identity=el('div');
      if(r.kind!=='figure')identity.append(colour(r));identity.append(el('span',r.item_no,'mono'),el('p',nowrapTail(r.name)));
      n.append(identity,el('span','skipped · '+(r.quantity??'Unknown')+' needed','mono'));
      n.append(button('Check','check_one',r.token));return n;
    }
    function skippedScreen() {
      const rows=skippedRows(),n=rows.length;
      stage.append(steps(1),el('h2','Skipped · '+n+(n===1?' entry':' entries')+' not checked yet'),el('p','Check them now, part by part, or leave them unchecked. Unchecked parts keep the copy at Not checked.'));
      const list=el('div');rows.forEach(r=>list.append(skippedRow(r)));stage.append(list);
      const choice=el('div',undefined,'check-skipped-choice');
      choice.append(button('Check the '+n+(n===1?' skipped part':' skipped parts'),'check_skipped',null,true),button('Leave them unchecked','leave_skipped'));stage.append(choice);
      const next=el('div',undefined,'check-next-step');next.setAttribute('inert','');next.setAttribute('aria-hidden','true');missingList(next);stage.append(next);
      const nav=el('div',undefined,'actions');nav.append(button('Back','back'),...undoButton('Undo last'));stage.append(nav);
    }
    // #1627: a damaged line of the Missing pass (frame 156): picture, name, identity and section, then the damaged stepper up to the pieces found.
    function damagedRow(r) {
      const name=nowrapTail((r.name||'').trim()||r.item_no),label=labelOf(r.token),have=stepFound(r,r.token),dmg=r.damaged||0;
      const n=el('div',undefined,'chk-found-row'),text=el('div',undefined,'chk-ft'),sub=el('div',undefined,'chk-fs');
      n.style.flexWrap='wrap';text.style.flex='1 1 180px';   // on a phone the stepper goes below the name
      sub.append(el('span',r.color_name+' · '),el('span',r.item_no,'mono'));if(label)sub.append(el('span',' · '+label));
      text.append(el('div',name,'chk-fn'),sub);
      const group=el('div',undefined,'d-open'),step=el('div',undefined,'step'),bl=el('b'),br=el('b');group.style.marginTop='0';
      group.setAttribute('role','group');group.setAttribute('aria-label','Damaged · '+name+(label?' · '+label:''));
      const less=btn('−','set_damaged',r.token),more=btn('+','set_damaged',r.token);less.dataset.delta='-1';more.dataset.delta='1';
      less.setAttribute('aria-label','One fewer damaged');more.setAttribute('aria-label','One more damaged');less.disabled=dmg<=0;more.disabled=dmg>=have;
      bl.append(less);br.append(more);step.append(bl,el('span',String(dmg)),br);
      group.append(el('i',undefined,'d-sw'),el('span','Damaged','chk-dmg-label'),step,el('span','of '+have,'mono chk-dmg-of'));
      n.append(pic(r,'chk-sm44'),text,group);return n;
    }
    function missingList(target, finishing=false) {
      target.replaceChildren();
      const byStep=new Map(stepRows(state).map(r=>[r.token,r])),misses=state.session.misses.map(t=>byStep.get(t)).filter(r=>r&&(r.missing||0)>0||r&&!state.session.sections?.[r.token]);
      const secs=state.session.sections||{},bySection=Object.keys(secs).length>0;
      // #1463: a by-section session lists one row per section step with missing parts, as the server keeps them in `misses`
      const total=misses.reduce((n,r)=>n+(r.missing||0),0);
      const heading=el('h2',bySection?'Missing · one row per section':'Missing so far · '+misses.length+(misses.length===1?' entry · ':' entries · ')+total+' missing');
      target.append(heading);
      const entries=el('div');misses.forEach(r=>entries.append(row(r,true,secs[r.token]?r.token:undefined)));target.append(entries);
      if(bySection){
        const lines=[...new Set(misses.filter(r=>secs[r.token]).map(r=>r.line))];
        for(const line of lines){
          const parts=misses.filter(r=>r.line===line);
          if(parts.length<2)continue;
          const r=parts[0],sum=parts.reduce((n,x)=>n+x.missing,0),each=parts.map(x=>(x.missing===1?'once':x.missing+' times')+' in '+labelOf(x.token));
          const full=state.rows.find(x=>x.token===line);
          target.append(el('p',((r.name||'').trim()||r.item_no)+' is missing '+joinAnd(each)+': the set misses '+sum+' of its '+(full?.quantity??'?')+'. The result is the same as a check in Inventory order.','chk-note'));
        }
      }
      target.append(el('p','Found one in the pile? Tap Found 1 and the count drops.'));
      const damagedRows=stepRows(state).filter(r=>r.kind==='part'&&(r.damaged||0)>0);
      if(damagedRows.length){
        const pieces=damagedRows.reduce((n,r)=>n+r.damaged,0),box=el('div',undefined,'bp-chk b-prime');   // the stepper's classes are drawn inside this scope only
        damagedRows.forEach(r=>box.append(damagedRow(r)));
        target.append(el('h2',bySection?'Damaged · one row per section':'Damaged so far · '+damagedRows.length+(damagedRows.length===1?' entry · ':' entries · ')+pieces+' damaged'),box);
      }
      if(finishing)target.append(button('Done · '+total+' still missing','finish_view',null,true));
    }
    function uncheckedList(rows) {
      const list=el('div'),toolbar=el('div',undefined,'check-toolbar');
      for(const [label,attr,options] of [['Search','search',null],['Filters','filter',[['all','All unchecked'],['part','Parts'],['figure','Figures']]],['Sort','sort',[['number','Inventory order'],['name','Name'],['largest','Required count']]]]) {
        const l=el('label',label),f=el(options?'select':'input');if(!options)f.type='search';f.dataset[attr]='';
        if(options)options.forEach(([v,text])=>{const o=el('option',text);o.value=v;f.append(o);});l.append(f);toolbar.append(l);
      }
      list.append(toolbar);const chips=el('div',undefined,'actions');chips.dataset.chips='';list.append(chips);const result=el('p',undefined,'mono');result.dataset.resultCount='';list.append(result);
      const entries=el('div');entries.dataset.listRows='';rows.forEach((r,i)=>{const n=row(r,false,secTokens(r.token).find(t=>state.session.answers[t]!=='answered'));n.dataset.listRow='';n.dataset.name=r.color_name+' '+r.item_no+' '+r.name;n.dataset.number=String(i).padStart(8,'0');n.dataset.count=r.quantity||0;n.dataset.state=r.kind;entries.append(n);});list.append(entries);lists(list);return list;
    }
    function render() {
      if(!running)return;
      const s=state.session, copyStatus=root.querySelector('[data-copy-status]'), note=root.querySelector('[data-restart-note]');
      if(note){note.hidden=!restarted(s);note.textContent=note.hidden?'':'Your earlier answers are kept. Undo brings them back.';}
      if(copyStatus){
        const pill=el('span',undefined,'check-pill'),dot=el('span','●');dot.setAttribute('aria-hidden','true');pill.dataset.status=state.copy.completeness||'unknown';
        pill.append(dot,el('span',({complete:'Complete',incomplete:'Incomplete',sealed:'Sealed'})[state.copy.completeness]||'Not checked'));copyStatus.replaceChildren(pill);
        // 3e: a running check shows the set line, the name and the progress; the status pill returns at the finish.
        copyStatus.hidden=!(s&&s.finished);
      }
      if(!s){renderTop(root,state);const tg=root.querySelector('[data-chk-tag]'),w=root.querySelector('[data-chk-saved]');if(tg){tg.textContent=state.copy.set_checked?'Set is checked':'Not checked';tg.className='tag dash';}if(w)w.textContent='';stage.replaceChildren(el('h2','Check undone'));const a=el('a','Start again','button primary');a.href=root.dataset.endpoint;stage.append(a);history.hidden=true;return;}
      renderTop(root,state);
      stage.replaceChildren();fillHistory();root.dataset.chkMode='other';
      if(s.finished) {
        history.hidden=true;stage.append(el('h2',queue.items.length?'Finish waiting to save':'Check saved'),el('p',figureMode?'Figure parts checked':state.copy.set_checked?'Set is checked':'Not marked as checked'));
        if(figureMode)stage.append(el('p','The set’s numbers and status are unchanged.'));
        else if(state.copy.completeness_source==='manual')stage.append(el('p','Your manual completeness stays unchanged.'));
        if(figureMode){const a=el('a','Done','button primary');a.href=root.dataset.doneUrl||root.dataset.endpoint;stage.append(a,button('Undo','undo'));return;}
        // #1782: a set check ends with what the set still lacks and where to go next; the same while the finish waits to save.
        const sum=(kind,field)=>state.rows.filter(r=>r.kind===kind).reduce((n,r)=>n+(r[field]||0),0);
        const gap=gapLine({parts:sum('part','missing'),damaged:sum('part','damaged'),figures:sum('figure','missing')});
        const actions=el('div',undefined,'actions'),back=el('a','Back to the set',gap?'button':'button primary');back.href=root.dataset.copyUrl;
        const lentEnd=!!state.lent_lines?.length;   // #1824: the lists below name the missing and damaged parts; the sentence stays only for missing minifigures
        if(gap){const order=el('a','Order missing parts','button primary');order.href=root.dataset.orderUrl;if(!lentEnd||sum('figure','missing'))stage.append(el('p',gap,'chk-note'));actions.append(order);}
        actions.append(back,button('Undo','undo'));stage.append(actions);if(lentEnd)stage.append(endLists());return;
      }
      if(!figureMode && s.cursor>=s.order.length && mode!=='finish' && s.spares==null && state.rows.some(r=>r.kind==='spare')) {
        // Last step of the set check: spare parts are opt in, and "No" is the default.
        history.hidden=false;stage.append(el('h2','Include spare parts?'),el('p','Spares are the extra pieces that came with the set. They are not counted.'));
        const choice=el('div',undefined,'check-spare-choice'),no=button('No, skip them','spares_no',null,true);
        choice.append(no,button('Yes, check them','spares_yes'));stage.append(choice);
        const nav=el('div',undefined,'actions');nav.append(button('Back','back'),...undoButton('Undo last'));stage.append(nav);
        no.autofocus=true;if(no.focus)no.focus({preventScroll:true});return;
      }
      if(s.cursor>=s.order.length && mode!=='finish' && mode!=='missing')mode=skippedRows().length?'skipped':'missing';
      if(mode==='skipped' && !skippedRows().length)mode='missing';
      if(mode==='skipped') {history.hidden=true;skippedScreen();return;}
      if(mode==='missing') {history.hidden=true;missingList(stage,true);stage.prepend(steps(2));stage.append(button('Back','back'),...undoButton('Undo last'));return;}
      if(mode==='finish') {
        history.hidden=false;stage.append(steps(3),el('h2','Finish'));
        const unchecked=state.rows.filter(r=>r.kind!=='spare' && (secTokens(r.token).length?secTokens(r.token).some(t=>s.answers[t]!=='answered'):s.answers[r.token]!=='answered'));   // #1463: a sectioned line is answered by its section steps
        const missing=state.rows.filter(r=>r.kind!=='spare').reduce((n,r)=>n+(r.missing||0),0);
        stage.append(el('p',missing?missing+' still missing':'Nothing missing'),el('p',unchecked.length+' entries still unchecked'));
        if(Object.keys(s.sections||{}).length){const box=el('div');missingList(box);stage.append(box);}   // #1463: one row per section
        if(unchecked.length)stage.append(uncheckedList(unchecked));
        if(figureMode)stage.append(el('p','Missing figure parts count on the figure, not on the set.'));
        else {
          const l=el('label',undefined,'check-confirm'),check=el('input');check.type='checkbox';check.id='set-checked';check.checked=!!state.copy.set_checked&&!unchecked.length;check.disabled=!!unchecked.length;l.append(check,el('span','Set is checked'));stage.append(l);
          stage.append(el('p',unchecked.length?'Available after the skipped parts and figures are answered.':'Inspect the build and figures first. With gaps, the copy stays Incomplete.'));
          if(state.copy.completeness_source==='manual')stage.append(el('p','Your manual completeness stays unchanged.'));
        }
        stage.append(button('Done','finish',null,true),button('Review missing parts','missing_view'),button('Back','back'),...undoButton('Undo'));return;
      }
      history.hidden=false;
      const stepTok=s.order[s.cursor],r=stepRow(stepTok);if(!r){stage.append(el('p','This inventory changed. Reload to continue.'));return;}
      const sec=s.sections?.[stepTok];
      if(current!==stepTok){count=stepNeed(r,stepTok);current=stepTok;damagedOpen=false;}   // #1601: key step UI state by step token; #1688: missing-only starts at Need, as the full check starts at the quantity
      const dmg=stepDamaged(r,stepTok);
      const missingRun=s.scope==='missing'&&r.kind!=='spare';
      root.dataset.chkMode='part';
      // The card of R3-02: the line, its picture, Need beside the part's name block in the part's own colour, the old stepper, Missing, Back, Skip, Undo.
      const heading=sec?labelOf(stepTok)+' · step '+(s.cursor+1)+' of '+s.order.length:r.kind==='figure'?'Figure review':r.kind==='spare'?'Spare pass · optional · not counted':(missingRun?'Missing part line ':'Part line ')+(s.cursor+1)+' of '+s.order.length;
      const scope=el('div',undefined,'bp-chk b-prime'),card=el('div',undefined,'card chk-card'),head=el('div',undefined,'chk-cardhead'),title=el('h2',heading,'lbl');
      if(missingRun)title.append(el('span','Missing only','tag chk-scope'));
      head.append(title,el('span','keys 1 to 9 count','chk-keys-note'));card.append(head,pic(r,'chk-bigpic'));
      const need=el('div',undefined,'cnt'),k=el('div',undefined,'k'),v=el('div',undefined,'v');
      k.append(el('div','Need','lbl'),el('div',stepNeed(r,stepTok)===null?'?':String(stepNeed(r,stepTok)),'chk-need'));
      const name=nowrapTail((r.name||'').trim()||r.item_no);paint(v,r);v.append(el('div',name,'chk-nm'));   // shown as every name: the times sign, the tail kept together (#630)
      const sub=el('div',undefined,'chk-sub');if(r.kind!=='figure')sub.append(el('span',r.color_name,'chk-colour'));sub.append(el('span',r.item_no,'mono chk-no'));v.append(sub);
      const outside=!!sec&&String(stepTok).split('@')[1]==='n';
      if(sec) {   // #1463: where else the line is asked; "Not in the model" has no other section
        const others=secTokens(r.token).filter(t=>t!==stepTok&&s.sections[t].q>0);
        v.append(el('div',sec.q+' in '+labelOf(stepTok)+others.map(t=>' · '+s.sections[t].q+' more in '+labelOf(t)).join('')+(others.length&&!outside?', asked there':''),'chk-sub'));
      }
      need.append(k,v);card.append(need);
      const lentLine=lentNote(state,r);if(lentLine)card.append(el('p',lentLine,'chk-note'));   // #1824: Need is the rest that is asked
      if(outside)card.append(el('p','In the inventory, but the 3D model does not use it.','chk-note'));
      const stepper=el('div',undefined,'chk-stepper'),minus=btn('−','decrease',null,'btn sec chk-sq'),found=btn('Found ×'+(count??'?')+(dmg>0?' · '+dmg+' damaged':''),'answer',stepTok,'btn chk-found'),plus=btn('+','increase',null,'btn sec chk-sq');
      minus.setAttribute('aria-label','Found count, '+count+', decrease');plus.setAttribute('aria-label','Found count, '+count+', increase');
      minus.disabled=count===null;plus.disabled=count===null;found.disabled=count===null;/* the buttons stay as drawn at the ends; action() keeps the count inside 0 and the quantity */stepper.append(minus,found,plus);card.append(stepper);
      const miss=btn('Missing','missing',stepTok,'btn sec chk-missing');miss.disabled=count===null;card.append(miss);
      if(r.kind==='part'&&r.quantity!==null&&count!==null) {   // #1575: a part line only; closed until opened (button or D key)
        const toggle=btn('Some are damaged','toggle_damaged',null,'btn sec chk-dmg-toggle');toggle.setAttribute('aria-expanded',String(damagedOpen));card.append(toggle);
        if(damagedOpen) {
          const have=stepFound(r,stepTok),group=el('div',undefined,'d-open'),dstep=el('div',undefined,'step'),bl=el('b'),br=el('b');group.setAttribute('role','group');group.setAttribute('aria-label','Damaged');
          const less=btn('−','set_damaged',stepTok),more=btn('+','set_damaged',stepTok);less.dataset.delta='-1';more.dataset.delta='1';
          less.setAttribute('aria-label','One fewer damaged');more.setAttribute('aria-label','One more damaged');less.disabled=dmg<=0;more.disabled=dmg>=have;
          bl.append(less);br.append(more);dstep.append(bl,el('span',String(dmg)),br);
          group.append(el('i',undefined,'d-sw'),el('span','Damaged','chk-dmg-label'),dstep,el('span','of '+have,'mono chk-dmg-of'));
          card.append(group,el('p','Damaged pieces are there, so they count as found.','chk-note'));
        }
      }
      const nav=el('div',undefined,'chk-nav');nav.append(btn('Back','back',null,'chk-link'),btn('Skip for later','skip',stepTok,'chk-link'),...undoButton('Undo','chk-link'));card.append(nav);
      const state_line=s.answers[stepTok]==='answered'?(dmg>0?((r.name||'').trim()||r.item_no)+': '+stepFound(r,stepTok)+' found, '+dmg+' damaged':'Recorded · '+(sec?sec.missing:r.missing)+' missing'):s.answers[stepTok]==='skipped'?'Skipped · still unchecked':missingRun?'Missing since the last check: '+(sec?sec.missing:r.missing)+' of '+(sec?sec.q:r.quantity):'';
      if(state_line)card.append(el('p',state_line,'chk-note'));
      if(r.parent_minifig)card.append(el('p','Figure parts · '+r.parent_minifig,'chk-note'));
      if(r.unresolved){const a=el('a','Unresolved · review in Tools & Admin','chk-note');a.href=root.dataset.unresolvedUrl;card.append(a);}
      if(r.kind==='spare')card.append(el('p','Spare · optional','chk-note'));
      if(r.kind==='figure') {
        if(r.parts_missing>0)card.append(el('p',r.parts_missing+(r.parts_missing===1?' part missing':' parts missing'),'chk-note chk-figure-parts'));
        if(r.parts_lines&&root.dataset.figureUrl){const link=el('a','Check figure parts','btn sec sm chk-figlink');link.href=root.dataset.figureUrl.replace(/\/0$/,'/'+encodeURIComponent(r.id));card.append(link);}
      }
      if(r.quantity===null)card.append(el('p','Required count unavailable · resolve the inventory first.','chk-note'));
      if(outside)stage.append(el('p','These lines are in the inventory, but not in the 3D model. They are checked before the minifigures, so nothing in the inventory is left out.'));
      stage.append(scope);scope.append(card);
    }
    const send=async payload=>{
      clearTimeout(slowTimer);slowTimer=setTimeout(()=>{status.className='check-saving';status.textContent='Saving';},400);
      try {
        const reply=await window.BrickRequest.send(root.dataset.endpoint,payload,{csrf:root.dataset.csrf,task:'repeat'});
        if(!reply?.state)throw new RequestError('server',null,'repeat');   // a reply without the saved state is not readable
        return reply.state;
      } finally {clearTimeout(slowTimer);}
    };
    let queue;
    // #1786: "Saved on this device" is said only when the stored queue, read back, holds every unsent answer as it is.
    const onDevice=()=>{
      try {return queue.items.length>0&&localStorage.getItem(queue.key)===JSON.stringify(queue.items);}
      catch(error){return false;}
    };
    // #1792: the words of a failed save. Only a RequestError has words of its own; the message of a browser error is never shown.
    function failure(error) {
      if(!(error instanceof RequestError))return say(null,'repeat');
      const lost=error.kind==='offline'||error.kind==='server';
      if(lost&&queue.items[0]?.action==='undo')return say(error,'add-undo');
      if(lost&&onDevice())return error.kind==='offline'?'No connection. Saved on this device; it is sent when you are back online.':'Something went wrong on the server. Saved on this device.';
      return say(error,'repeat');
    }
    function saved(result,pending,error,completed) {
      clearTimeout(savedTimer);
      const wasLost=lostUndo;lostUndo=!!error&&queue.items[0]?.action==='undo';
      if(lostUndo&&!wasLost)render();   // Undo stays on the page also when it took back the only answer
      if(error){status.className='check-waiting';status.textContent=failure(error);retry.hidden=false;return;}
      const moved=!!result.session&&result.session.id!==confirmed.session?.id;
      if(moved){storageKey=keyOf(result.session);stateKey=storageKey+':state';queue.rekey(storageKey);}   // #1795: Undo brought the replaced check back
      confirmed=merge(confirmed,result);
      if(!pending){state=clone(confirmed);if(moved)queue.items.forEach(p=>{if(p.action!=='undo')apply(state,p);});localStorage.setItem(stateKey,JSON.stringify(state));root.dataset.direction='none';if(completed?.action==='select')current=null;render();showDone();status.className='';status.textContent=completed?.action==='undo'?'✓ Undone':'✓ Saved';const when=root.querySelector('[data-chk-saved]');if(when)when.textContent=state.session&&!state.session.finished?'Saved just now · resume any time':'';retry.hidden=true;saveUndo.hidden=!canUndo();savedTimer=setTimeout(()=>{status.textContent='';saveUndo.hidden=true;},5000);}
    }
    try {
      queue=new Queue(localStorage,storageKey,send,saved);
      if(queue.items.length){const cached=JSON.parse(localStorage.getItem(stateKey)||'null');if(cached)state=cached;else queue.items.forEach(p=>{if(p.action!=='undo')apply(state,p);});showDone();}
    } catch(error){status.textContent='Local storage is unavailable. Enable storage and reload before checking.';return;}
    function action(name,token,delta) {
      if(name==='undo'&&lostUndo){status.className='';status.textContent='Saving';queue.flush();return;}
      if(!state.session||leaving(confirmed.session,queue.items))return;
      root.dataset.direction=['back','undo'].includes(name)?'back':['answer','missing','skip','next','select','check_skipped','check_one'].includes(name)?'forward':'none';
      if(name==='show_found'){allChecked=true;render();return;}
      if(name==='finish_view'){mode='finish';render();return;}
      if(name==='missing_view'){mode='missing';render();return;}
      if(name==='image_retry'){render();return;}
      if(name==='decrease'||name==='increase'){count=Math.max(0,Math.min(stepNeed(stepRow(current),current),count+(name==='increase'?1:-1)));render();return;}
      if(name==='toggle_damaged'){const line=stepRow(current);if(mode==='part'&&line?.kind==='part'&&line.quantity!==null){damagedOpen=!damagedOpen;render();}return;}
      if(name==='leave_skipped'){mode='missing';render();return;}
      if(name==='back'&&mode==='finish'){mode='missing';render();return;}
      if(name==='back')mode='part';
      if(name==='select')mode='part';
      const payload={action:name,token:token||current,operation:crypto.randomUUID(),session:state.session.id};
      if(name==='missing'){payload.action='answer';payload.found=0;}
      // set_count starts from the missing count as shown (at most the need), so a line with more missing than it needs still moves one step (#649)
      if(name==='set_count'){const line=stepRows(state).find(r=>r.token===token);if(!line)return;const need=missNeed(state,token);if(need!==null){const sg=missGap(state,token),gap=sg!==null?sg:(line.missing||0);payload.found=need-Math.max(0,Math.min(need,gap+Number(delta)));}else{if(line.quantity===null)return;payload.found=line.quantity-Math.max(0,Math.min(line.quantity,Math.min(line.quantity,line.missing||0)+Number(delta)));}}   // #1682: missing-only counts within need
      if(name==='answer')payload.found=count;
      if(payload.found!==undefined){const shown=stepRow(payload.token)?.quantity;if(shown!=null)payload.of=shown;}   // #1822: the quantity this count belongs to
      if(name==='set_damaged'){
        const line=stepRow(token);if(!line||line.kind!=='part'||line.quantity===null)return;
        const have=stepFound(line,token),next=Math.max(0,Math.min(have,stepDamaged(line,token)+Number(delta)));
        if(next===stepDamaged(line,token))return;
        payload.token=token;payload.damaged=next;
      }
      if(name==='check_skipped'||name==='check_one'){payload.action='recheck';payload.token=null;if(name==='check_one')payload.tokens=[token];mode='part';}
      if(name==='spares_yes'||name==='spares_no'){payload.action='spares';payload.include=name==='spares_yes';mode='part';}
      if(name==='finish'&&!figureMode)payload.checked=!!root.querySelector('#set-checked')?.checked;
      const prior=clone(state);
      if(name==='undo') {
        mode='part';
        if(!canUndo())return;
        if(undoStates.length)state=undoStates.pop();
      } else {undoStates.push(prior);apply(state,payload);}
      try {localStorage.setItem(stateKey,JSON.stringify(state));queue.add(payload);}
      catch(error){state=prior;if(name!=='undo')undoStates.pop();status.textContent='Local storage is full. Free space and try again.';render();return;}
      clearTimeout(savedTimer);saveUndo.hidden=true;status.className='';status.textContent='Saving';render();
    }
    root.querySelector('[data-resume]')?.addEventListener('click',event=>{event.preventDefault();running=true;root.querySelector('[data-start]').hidden=true;body.hidden=false;render();});
    root.addEventListener('click',event=>{const b=event.target.closest('[data-action]');if(b&&!b.disabled)action(b.dataset.action,b.dataset.token,b.dataset.delta);});
    retry.onclick=()=>queue.flush();window.addEventListener('online',()=>queue.flush());
    document.addEventListener('keydown',event=>{
      if(!running||/INPUT|TEXTAREA|SELECT/.test(event.target.tagName)||event.target.isContentEditable||document.querySelector('dialog[open]'))return;
      const active=mode==='part'&&state.session&&state.session.cursor<state.session.order.length;
      const line=stepRow(current),damaged=active&&damagedOpen&&line?{open:true,found:stepFound(line,current),now:stepDamaged(line,current)}:null;
      const command=keyCommand(event.key,event.metaKey||event.ctrlKey,active,stepNeed(line,current),damaged);
      if(command){event.preventDefault();if(command.count!==undefined)count=command.count;if(command.delta!==undefined)action(command.action,current,command.delta);else if(command.action)action(command.action);else{root.dataset.direction='none';render();}}
    });
    body.hidden=!running;render();queue.flush();
  }
  document.addEventListener('DOMContentLoaded',()=>{document.querySelectorAll('[data-check-list]').forEach(lists);const root=document.querySelector('#bw-checker');if(root)mount(root);});
})();
