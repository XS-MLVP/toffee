/* A table searches data for all rows, but only attaches one page to the DOM. */
const CoverageTables = (() => {
  const pageSize = Number(document.body.dataset.coveragePageSize);
  const mounted = new WeakSet();
  const states = new Map();
  const filters = new WeakMap();
  function mount(region, records, renderRow, view = 'site') {
    if (mounted.has(region)) return;
    mounted.add(region);
    const body = region.querySelector('tbody');
    const controls = region.querySelector('[data-filter-controls]');
    const query = controls.querySelector('[data-filter-query]');
    const mode = controls.querySelector('[data-filter-mode]');
    const count = controls.querySelector('[data-filter-count]');
    const key = `${view}/${region.dataset.coverageFilter}`;
    if (!records) {
      const first = [...body.rows].map(row => [row.dataset.status, row.dataset.search, row]);
      const tail = region.querySelector('[data-filter-tail]');
      records = tail ? first.concat(JSON.parse(tail.textContent)) : first;
      renderRow = cells => {
        if (typeof cells !== 'string') return cells;
        const row = document.createElement('tr');
        // This is escaped cell markup produced by the Python renderer, never text from the search box.
        row.innerHTML = cells;
        return row;
      };
    }
    const index = records.map(([status, text, data]) => [status, text.toLowerCase(), data]);
    const pager = document.createElement('div');
    pager.className = 'pager';
    pager.setAttribute('role', 'group');
    pager.setAttribute('aria-label', 'Table pagination');
    const button = label => {
      const element = document.createElement('button');
      element.type = 'button';
      element.textContent = label;
      return element;
    };
    const prev = button('Previous');
    const next = button('Next');
    const label = document.createElement('label');
    const jump = document.createElement('input');
    jump.type = 'number';
    jump.min = '1';
    jump.step = '1';
    const pages = document.createElement('span');
    label.append('Page ', jump, pages);
    pager.append(prev, label, next);
    controls.after(pager);
    const saved = states.get(key) || (view === 'site' ? history.state?.coverageTables?.[key] : null);
    let page = saved?.page || 1;
    if (saved) {
      query.value = saved.query;
      if ([...mode.options].some(option => option.value === saved.mode)) mode.value = saved.mode;
    }
    let matching = [];
    let timer;
    function save() {
      const value = {query: query.value, mode: mode.value, page};
      states.delete(key);
      states.set(key, value);
      if (states.size > 64) states.delete(states.keys().next().value);
      if (view === 'site') {
        const state = history.state || {};
        try {
          history.replaceState({...state, coverageTables: {...state.coverageTables, [key]: value}}, '');
        } catch { /* Some local WebViews disable history state updates. */ }
      }
    }
    function draw() {
      const max = Math.max(1, Math.ceil(matching.length / pageSize));
      page = Math.min(max, Math.max(1, page));
      const start = (page - 1) * pageSize;
      const end = Math.min(matching.length, start + pageSize);
      body.replaceChildren(...matching.slice(start, end).map(row => renderRow(row[2])));
      count.textContent = !matching.length ? 'No matching results' : matching.length <= pageSize
        ? `${matching.length} of ${index.length} shown`
        : `${start + 1}–${end} of ${matching.length} matches (${index.length} total)`;
      pager.hidden = max === 1;
      prev.disabled = page === 1;
      next.disabled = page === max;
      jump.value = page;
      jump.max = max;
      pages.textContent = ` of ${max}`;
    }
    function filter(reset) {
      clearTimeout(timer);
      const terms = query.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
      const show = mode.value;
      matching = show === 'all' && !terms.length ? index : index.filter(([status, text]) =>
        (show === 'all' || (show === 'gaps' ? status : status === show)) && terms.every(term => text.includes(term)));
      if (reset) page = 1;
      draw();
      if (reset) save();
    }
    query.addEventListener('input', () => {
      clearTimeout(timer);
      if (index.length > pageSize) timer = setTimeout(() => filter(true), 100);
      else filter(true);
    });
    mode.addEventListener('change', () => filter(true));
    filters.set(region, (status, bin) => {
      if (bin != null && region.dataset.coverageFilter === 'bins') {
        // Tail rows are still inert markup. Compare the encoded ID without
        // materializing any of those rows until their page is selected.
        const encoded = encodeURIComponent(bin).replace(/[!'()*]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
        const idx = index.findIndex(([, , row]) => {
          if (typeof row === 'string') return row.includes(`data-bin-id="${encoded}"`);
          return row.data ? row.data[0] === bin : row.querySelector('[data-bin-id]')?.dataset.binId === encoded;
        });
        if (idx === -1) return;
        query.value = '';
        mode.value = 'all';
        page = Math.floor(idx / pageSize) + 1;
        filter(false);
        const row = body.rows[idx % pageSize];
        for (const other of body.rows) other.classList.toggle('target-bin', row === other);
        row.scrollIntoView({block: 'center'});
        return;
      }
      if (![...mode.options].some(option => option.value === status)) return;
      query.value = '';
      mode.value = status;
      filter(true);
    });
    function go(value) {
      page = value;
      draw();
      save();
    }
    prev.addEventListener('click', () => go(page - 1));
    next.addEventListener('click', () => go(page + 1));
    jump.addEventListener('change', () => go(Math.trunc(jump.valueAsNumber) || 1));
    controls.hidden = false;
    filter(false);
  }
  function scan(root, view = 'site') {
    for (const region of root.querySelectorAll('[data-coverage-filter]')) {
      if (mounted.has(region)) continue;
      const details = region.closest('details');
      if (details && !details.open) {
        details.addEventListener('toggle', function mountWhenOpen() {
          if (!details.open) return;
          details.removeEventListener('toggle', mountWhenOpen);
          mount(region, null, null, view);
        });
      } else mount(region, null, null, view);
    }
  }
  function apply(root, params) {
    const status = params.get('status');
    if (!status && !params.has('bin')) return;
    for (const region of root.querySelectorAll('[data-coverage-filter]')) filters.get(region)?.(status, params.get('bin'));
  }
  if (!document.querySelector('[data-single-report]')) {
    scan(document);
    const route = () => apply(document, new URLSearchParams(location.hash.slice(1)));
    window.addEventListener('hashchange', route);
    route();
  }
  return {mount, scan, apply};
})();
