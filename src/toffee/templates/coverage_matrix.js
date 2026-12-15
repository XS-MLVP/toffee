/* Look up either a test's coverage or an item's contributing tests in this report. */
const CoverageMatrix = (() => {
  const instances = new WeakMap();
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  function link(text, href) {
    const a = el('a', text);
    a.href = href;
    return a;
  }
  function button(text, click) {
    const node = el('button', text);
    node.type = 'button';
    node.addEventListener('click', click);
    return node;
  }
  function group(indices, key) {
    const groups = new Map();
    for (const i of indices) {
      const id = key(i);
      if (!groups.has(id)) groups.set(id, []);
      groups.get(id).push(i);
    }
    return [...groups.values()];
  }
  function build(root, lookupData) {
    const find = key => root.querySelector(`[data-${key}]`);
    const prefix = lookupData ? '#matrix?' : '#';
    let siteData, tests, items;
    const table = root.querySelector('table');
    const dialog = root.querySelector('dialog');
    const content = dialog.querySelector('div');
    const pager = find('matrix-pages');
    const controls = root.querySelector('.filter-bar');
    const selection = find('selection');
    const grouped = find('groups'), files = find('files'), unique = find('unique');
    const result = find('result'), byTest = find('test'), byName = find('function');
    const height = 20, width = 8;
    let itemIds, testIds;
    let top, left, selectedTest, selectedItem, rows, columns;
    function filter() {
      top = left = 0;
      const testTerm = byTest.value.toLowerCase(), functionTerm = byName.value.toLowerCase();
      const gaps = find('gap').checked;
      const matches = testIds.filter(i => {
        const status = tests[i][1];
        return (!unique.checked || selectedItem == null || items[selectedItem].cells[i].some(b => b[4])) &&
          tests[i][0].toLowerCase().includes(testTerm) &&
          (result.value === 'all' || result.value === status || (result.value === 'failed' && ['FAIL', 'ERROR'].includes(status)));
      });
      const targets = itemIds.filter(i => {
        const item = items[i];
        return (!gaps || item.gap) && `${item.group} ${item.name}`.toLowerCase().includes(functionTerm) &&
          (!unique.checked || selectedTest == null || item.cells[selectedTest].some(b => b[4]));
      });
      rows = group(targets, i => grouped.checked ? items[i].group : i);
      columns = group(matches, i => files.checked ? tests[i][0].split('::')[0] : i);
      draw();
    }
    function open(entries) {
      content.replaceChildren(el('h2', 'Hit evidence'));
      let offset = 0;
      const more = button('Show more', append);
      function append() {
        more.remove();
        for (const [r, c, b] of entries.slice(offset, offset + 30)) {
          const [name, hits, total, required, exclusive, state, passed] = b;
          const line = el('section');
          const bin = el('h3');
          const sep = items[r].href.startsWith('#') ? '?' : '#';
          bin.append(link(name, `${items[r].href}${sep}bin=${encodeURIComponent(b[7])}`), exclusive ? ' · Unique' : '');
          line.append(link(`${items[r].group} · ${items[r].name}`, items[r].href), bin,
            link(tests[c][0], tests[c][2]), el('p', `${tests[c][1]} · ${hits} ${hits === 1 ? 'hit' : 'hits'} from this test`),
            el('p', `This run: ${total} / ${required} required · PASS hits ${passed ?? '—'} · ${state}`, 'muted'),
            selectedItem != null ? link('Look up covered items', `${prefix}case=${c}`)
                                 : link('Look up contributing tests', `${prefix}item=${r}`));
          content.append(line);
        }
        offset += 30;
        if (offset < entries.length) content.append(more);
      }
      append();
      dialog.showModal();
      dialog.scrollTop = 0;
    }
    content.addEventListener('click', event => { if (event.target.closest('a')) dialog.close(); });
    function draw() {
      pager.replaceChildren();
      function pagination(label, start, size, length, go) {
        const prev = button(`← ${label}`, () => { go(start - size); draw(); });
        const next = button(`${label} →`, () => { go(start + size); draw(); });
        prev.disabled = start === 0;
        next.disabled = start + size >= length;
        pager.append(prev, el('span', length ? `${start+1}–${Math.min(length, start+size)} of ${length}` : 'No matches'), next);
      }
      if (selectedTest != null) pagination('Rows', top, height, rows.length, v => { top = v; });
      else pagination('Columns', left, width, columns.length, v => { left = v; });
      table.replaceChildren();
      if (!rows.length || !columns.length) return;
      const visible = columns.slice(left, left + width);
      const colByTest = new Map();
      visible.forEach((ids, col) => { for (const i of ids) colByTest.set(i, col); });
      const head = table.createTHead().insertRow();
      head.append(el('th', 'Function / Test'));
      for (const ids of visible) {
        const [name, status, href] = tests[ids[0]];
        const th = el('th');
        if (files.checked) th.append(button(`${name.split('::')[0]} (${ids.length})`, () => {
          byTest.value = name.split('::')[0]; files.checked = false; filter();
        }));
        else {
          th.append(link(name.split('::').at(-1), href), el('small', status));
          th.title = name;
        }
        head.append(th);
      }
      const body = table.createTBody();
      for (const targets of rows.slice(top, top + height)) {
        const tr = body.insertRow();
        const item = items[targets[0]];
        const th = el('th');
        th.scope = 'row';
        if (grouped.checked) th.append(button(`${item.group} (${targets.length})`, () => {
          byName.value = item.group; grouped.checked = false; filter();
        }));
        else th.append(link(item.name, item.href), el('small', `${item.group} · ${item.kind === 'points' ? 'Point' : 'Cross'}`));
        tr.append(th);
        const cells = visible.map(() => ({entries: [], states: new Set(), distinct: new Set()}));
        for (const r of targets) for (const [id, col] of colByTest) {
          const dest = cells[col];
          for (const b of items[r].cells[id]) {
            if (unique.checked && !b[4]) continue;
            dest.distinct.add(JSON.stringify([r, b[7]]));
            dest.states.add(tests[id][1]);
            dest.entries.push([r, id, b]);
          }
        }
        for (const [column, {entries, states, distinct}] of cells.entries()) {
          const ids = visible[column];
          const cell = tr.insertCell();
          if (!entries.length) { cell.textContent = '—'; continue; }
          const show = button(String(distinct.size), () => open(entries));
          show.dataset.verdict = states.size > 1 ? 'Mixed' : [...states][0];
          show.title = `${distinct.size} distinct bins · ${[...states].join(', ')}`;
          show.setAttribute('aria-label', `${item.name}, ${tests[ids[0]][0]}: ${show.title}`);
          show.append(el('small', show.dataset.verdict));
          cell.append(show);
        }
      }
    }
    function reset(status) {
      byName.value = byTest.value = '';
      result.value = selectedItem != null && status ? status : 'all';
      if (!result.value) result.value = 'all';
      unique.checked = find('gap').checked = false;
      grouped.checked = files.checked = false;
      filter();
    }
    controls.addEventListener('input', filter);
    find('clear').addEventListener('click', () => reset());
    return params => {
      dialog.close();
      content.replaceChildren();
      find('prompt').hidden = false;
      find('lookup').hidden = true;
      const id = key => /^\d+$/.test(params.get(key)) ? Number(params.get(key)) : null;
      selectedItem = id('item');
      selectedTest = id('case');
      if ((selectedItem == null) === (selectedTest == null)) return;
      [tests, items] = lookupData ? lookupData(selectedItem, selectedTest)
                                 : (siteData ??= JSON.parse(find('cells').textContent));
      const byItem = selectedItem != null;
      if (byItem) {
        const item = items[selectedItem];
        if (!item) return;
        itemIds = [selectedItem];
        testIds = Object.keys(item.cells).map(Number);
        selection.replaceChildren('Contributing tests for ', link(`${item.group} · ${item.name}`, item.href));
      } else {
        const test = tests[selectedTest];
        if (!test) return;
        testIds = [selectedTest];
        itemIds = Object.keys(items).map(Number).filter(i => items[i].cells[selectedTest]);
        selection.replaceChildren('Covered items for ', link(test[0], test[2]));
      }
      for (const field of [byName, grouped, find('gap')]) field.closest('label').hidden = byItem;
      for (const field of [byTest, files, result]) field.closest('label').hidden = !byItem;
      find('prompt').hidden = true;
      find('lookup').hidden = false;
      reset(params.get('status'));
    };
  }
  function show(parent, params, lookupData) {
    const root = parent.querySelector('[data-matrix]');
    if (!root) return;
    if (!instances.has(root)) instances.set(root, build(root, lookupData));
    instances.get(root)(params);
  }
  if (!document.querySelector('[data-single-report]')) {
    const route = () => show(document, new URLSearchParams(location.hash.slice(1)));
    window.addEventListener('hashchange', route);
    route();
  }
  return {show};
})();
