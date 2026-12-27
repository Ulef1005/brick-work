/* What the pages of a custom set's parts list share: the Add page (#1874) and New version (#1877). */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const MAX_PARTS = 5 * 1024 * 1024;

  const num = value => Number(value).toLocaleString('en-US');
  const count = (value, word) => num(value) + ' ' + word + (value === 1 ? '' : 's');
  const totals = (lines, pieces) => count(lines, 'line') + ' · ' + count(pieces, 'part');
  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const textNode = text => document.createTextNode(text);

  /* The first sentence bold, as text nodes. */
  const refuse = (box, text) => {
    const found = /^([\s\S]*?[.!?])(\s[\s\S]*)?$/.exec(text);
    box.replaceChildren(el('b', found ? found[1] : text), textNode(found && found[2] ? found[2] : ''));
    box.hidden = false;
  };
  const clearRefusal = box => {
    box.replaceChildren();
    box.hidden = true;
  };

  /* Disables the buttons while a request runs; the answer gives them and a lost focus back. */
  const lock = (buttons, setBusy) => {
    const before = document.activeElement;
    setBusy(true);
    buttons.forEach(button => { button.disabled = true; });
    return () => {
      setBusy(false);
      buttons.forEach(button => { button.disabled = false; });
      const now = document.activeElement;
      if (before && (!now || now === document.body || now === before)) before.focus();
    };
  };

  /* The sentence for a file the server would refuse by its name or size, or null. */
  const fileRefusal = (picked, sentences) => {
    if (!/\.(xml|csv|ldr|mpd|io)$/i.test(picked.name)) return sentences.badFile;
    return picked.size > MAX_PARTS ? sentences.tooLarge : null;
  };

  /* The card of a group and its title; returns the title for the announcement, '' for an empty group. */
  const groupTitle = (name, words, group, size) => {
    const title = words + ' · ' + (size || totals(group.lines, group.parts));
    $('cs-' + name).hidden = !group.lines;
    $('cs-' + name + '-title').textContent = title;
    return group.lines ? title : '';
  };

  /* The first lines of a group; its button shows the rest and moves to the first new one.
     A group whose name is in `opened` stays open when it is filled again. */
  const fill = (name, group, first, make, label, opened) => {
    const nodes = group.entries.map(entry => make(entry));
    const open = Boolean(opened) && opened.has(name);
    nodes.forEach((node, i) => { node.hidden = !open && i >= first; });
    $('cs-' + name + '-rows').replaceChildren(...nodes);
    const more = $('cs-' + name + '-more');
    const rest = nodes.length - first;
    more.hidden = open || rest <= 0;
    more.textContent = rest > 0 ? label(rest) : '';
    more.onclick = () => {
      if (opened) opened.add(name);
      nodes.forEach(node => { node.hidden = false; });
      more.hidden = true;
      if (!nodes[first]) return;
      nodes[first].setAttribute('tabindex', '-1');
      nodes[first].focus();
    };
  };
  const andMore = rest => 'and ' + num(rest) + ' more ' + (rest === 1 ? 'line' : 'lines');

  /* The rows of one page, with the answers to "Check these".
     colours: id -> rgb; blocked(): no answer can be given now; changed(): an answer was given or taken back. */
  const lists = ({colours, blocked, changed}) => {
    const answers = new Map();   // position -> 'confirm' | 'refuse'
    let checkButtons = [];

    const chip = color => {
      const node = el('span', color.name, 'k-chip');
      const rgb = colours.get(color.id);
      const ink = rgb ? window.BrickRequest.ink(rgb) : null;
      if (ink) {
        node.style.background = '#' + rgb;
        node.style.color = ink;
      } else node.className = '';
      return node;
    };
    /* quantity: the words at the right; spare: marked after the number. */
    const row = (entry, {quantity, spare} = {}) => {
      const node = el('div', null, 'nrow');
      const id = el('div', null, 'id');
      const item = entry.item;
      if (item) {
        const tile = el('div', item.kind === 'part' ? 'Part' : 'Figure', 'ptile');
        tile.setAttribute('aria-hidden', 'true');
        const meta = el('span', null, 'k-meta');
        if (item.color && item.color.name !== null && item.color.name !== undefined) meta.append(chip(item.color));
        meta.append(el('span', item.number + (spare ? ' · spare' : ''), 'mono'));
        id.append(el('b', item.name), meta);
        node.append(tile);
      } else {
        id.append(el('b', entry.raw_number, 'mono'));
        if (entry.raw_color !== null && entry.raw_color !== undefined && entry.raw_color !== '') id.append(el('span', 'colour ' + entry.raw_color));
      }
      node.append(id, el('span', quantity === undefined ? num(entry.quantity) + ' ×' : quantity, 'mono k-qty'));
      return node;
    };

    const press = () => checkButtons.forEach(({button, position, answer}) => {
      button.setAttribute('aria-pressed', String(answers.get(position) === answer));
    });
    const checkLine = entry => {
      const node = el('div', null, 'k-check');
      const said = el('p', null, 'k-p');
      said.append(textNode('In the file: '), el('span', entry.raw_number, 'mono'));
      const actions = el('div', null, 'k-actions');
      [['confirm', 'Confirm', 'Confirm '], ['refuse', 'Not this part', 'Not this part: ']].forEach(([answer, text, label]) => {
        const button = el('button', text);
        button.setAttribute('type', 'button');
        button.setAttribute('aria-label', label + entry.raw_number);
        button.addEventListener('click', () => {
          if (blocked()) return;
          if (answers.get(entry.position) === answer) answers.delete(entry.position);
          else answers.set(entry.position, answer);
          press();
          if (changed) changed();
        });
        checkButtons.push({button, position: entry.position, answer});
        actions.append(button);
      });
      node.append(said, row(entry), actions);
      return node;
    };

    /* "Check these" and "Not matched"; returns their titles for the announcement. */
    const show = (check, unmatched) => {
      checkButtons = [];
      const said = [groupTitle('check', 'Check these', check), groupTitle('unmatched', 'Not matched', unmatched)];
      fill('check', check, 2, checkLine, andMore);
      press();
      $('cs-check-text').textContent = check.lines === 1
        ? 'This was not found exactly, but a similar part was. A line you do not confirm is kept with the ones that were not matched.'
        : 'These were not found exactly, but a similar part was. Lines you do not confirm are kept with the ones that were not matched.';
      $('cs-check-all').hidden = check.lines < 2;
      $('cs-check-all').textContent = 'Confirm all ' + count(check.lines, 'line');
      fill('unmatched', unmatched, 2, row, andMore);
      $('cs-unmatched-text').textContent = unmatched.lines === 1
        ? 'The catalogue does not know this one. It is kept under Unresolved items and does not count until you match it. Nothing is guessed.'
        : 'The catalogue does not know these. They are kept under Unresolved items and do not count until you match them. Nothing is guessed.';
      return said;
    };

    const reset = () => {
      answers.clear();
      checkButtons = [];
    };
    /* Returns the sentence to announce. */
    const confirmAll = entries => {
      entries.forEach(entry => answers.set(entry.position, 'confirm'));
      press();
      if (changed) changed();
      return 'All ' + count(entries.length, 'line') + ' confirmed.';
    };
    const choices = entries => entries.filter(entry => answers.has(entry.position))
      .map(entry => ({position: entry.position, answer: answers.get(entry.position)}));

    return {answers, row, show, reset, confirmAll, choices};
  };

  window.BrickCustomParts = {num, count, totals, el, textNode, refuse, clearRefusal, lock, fileRefusal, groupTitle, fill, andMore, lists};
})();
