/* #1875: "Match by hand" for an open line of a custom set: one shared form, opened in one line at a time. */
(() => {
  const section = document.getElementById('custom-lines');
  const blank = section && section.querySelector('[data-cl-form]');
  if (!blank) return;
  let open = null;

  const label = found => `${found.label || found.number || 'No number'} · ${found.name || 'Unnamed item'}`;

  const build = line => {
    const form = blank.content.firstElementChild.cloneNode(true);
    const find = selector => form.querySelector(selector);
    const kinds = [...form.querySelectorAll('[name="kind"]')];
    const item = find('[name="item"]'), query = find('[data-cl-query]'), results = find('[data-cl-results]');
    const message = find('[data-cl-message]'), choice = find('[data-cl-choice]');
    const colourField = find('[data-cl-colour]'), colour = find('[name="colour"]'), submit = find('[type="submit"]');
    let asked = 0, timer = null, sent = false;
    find('[name="line"]').value = line;

    const kind = () => (kinds.find(radio => radio.checked) || kinds[0]).value;
    const ready = () => { submit.disabled = sent || !item.value || (kind() === 'part' && !colour.value); };
    const say = text => { message.textContent = text; message.hidden = !text; };
    // Also makes every answer still on its way an old one.
    const clear = () => {
      asked += 1;
      clearTimeout(timer);
      item.value = '';
      choice.textContent = '';
      choice.hidden = true;
      results.replaceChildren();
      results.hidden = true;
      say('');
      ready();
    };
    const choose = found => {
      item.value = found.item_id;
      choice.textContent = `Chosen: ${label(found)}`;
      choice.hidden = false;
      results.hidden = true;
      ready();
      (submit.disabled ? colour : submit).focus();
    };
    const ask = async () => {
      const text = query.value.trim();
      if (!text) return;
      const mine = asked, type = kind();
      let data = null;
      try {
        const response = await fetch(`${form.dataset.search}?type=${type}&q=${encodeURIComponent(text)}&sort=number`);
        const body = await response.json();
        if (response.ok && !body.error) data = body;
      } catch (error) {
        data = null;
      }
      if (mine !== asked) return;
      if (!data) { say('The search did not work. Try again.'); return; }
      const found = data.items.slice(0, 20);
      if (!found.length) { say(`No ${type} found.`); return; }
      results.replaceChildren(...found.map(entry => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'bi-btn';
        button.textContent = label(entry);
        button.addEventListener('click', () => choose(entry));
        return button;
      }));
      results.hidden = false;
    };

    query.addEventListener('input', () => { clear(); timer = setTimeout(ask, 250); });
    query.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
    kinds.forEach(radio => radio.addEventListener('change', () => {
      const figure = kind() === 'minifigure';
      colourField.hidden = figure;
      colour.disabled = figure;
      colour.required = !figure;
      clear();
      ask();
    }));
    colour.addEventListener('change', ready);
    form.addEventListener('submit', event => {
      if (sent) { event.preventDefault(); return; }
      sent = true;
      ready();
    });
    ready();
    return {form, query, stop: clear};
  };

  const close = () => {
    open.stop();
    open.form.remove();
    open.button.setAttribute('aria-expanded', 'false');
    open = null;
  };

  section.querySelectorAll('[data-cl-open]').forEach(button => {
    button.hidden = false;
    button.addEventListener('click', () => {
      const again = open && open.button === button;
      if (open) close();
      if (again) { button.focus(); return; }
      const line = button.closest('[data-cl-line]');
      open = {...build(line.dataset.clLine), button};
      line.querySelector('[data-cl-slot]').append(open.form);
      button.setAttribute('aria-expanded', 'true');
      open.query.focus();
    });
  });
})();
