(() => {
  // The embedded JSON stays unparsed until the user enters a functional detail.
  let groups;
  const byId = id => document.getElementById(id);
  const detail = byId('detail');
  const pct = value => `${value.toFixed(2)}%`;
  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function link(label, href) {
    const node = el('a', label);
    node.href = href;
    return node;
  }
  function heading(text) {
    const node = el('h1', text);
    node.tabIndex = -1;
    return node;
  }
  function back(label, href) {
    const node = el('p');
    node.append(link(`← ${label}`, href));
    return node;
  }
  function row(cells) {
    const node = el('tr');
    cells.forEach((value, index) => {
      const cell = el(index ? 'td' : 'th');
      if (!index) cell.scope = 'row';
      cell.append(value);
      node.append(cell);
    });
    return node;
  }
  function table(parent, key, view, searchLabel, columns, records, render, bins = false) {
    const region = el('div');
    region.dataset.coverageFilter = key;
    const controls = byId('item-filters').content.cloneNode(true);
    controls.querySelector('[data-query-label]').textContent = searchLabel;
    const mode = controls.querySelector('[data-filter-mode]');
    if (bins) {
      for (const [value, label] of [['zero', 'Zero hits'], ['partial', 'Below threshold (hit)'], ['illegal', 'Illegal hits']]) {
        mode.add(new Option(label, value));
      }
    }
    mode.value = records.some(([status]) => status) ? 'gaps' : 'all';
    const scroll = el('div', undefined, 'table-scroll');
    const grid = el('table');
    const head = el('tr');
    for (const label of columns) {
      const th = el('th', label);
      th.scope = 'col';
      head.append(th);
    }
    grid.createTHead().append(head);
    grid.createTBody();
    scroll.append(grid);
    region.append(controls, scroll);
    parent.append(region);
    CoverageTables.mount(region, records, render, view);
  }
  function binStatus(kind, hits, required) {
    if (kind === 'illegal' && hits) return 'illegal';
    if (kind === 'normal' && hits < required) return hits ? 'partial' : 'zero';
    return '';
  }
  function* bins(item, definition, type) {
    const point = type === 'points';
    const excluded = item.excluded_bins || {};
    for (const bin of (point ? definition.bins : item.bins || [])) {
      const id = point ? bin.name : bin.id;
      const name = point ? id : bin.label;
      const kind = point && Object.hasOwn(excluded, id) ? 'excluded' : bin.kind;
      const hits = Object.hasOwn(item.counts, id) ? item.counts[id] : 0;
      const required = point ? bin.at_least : definition.at_least;
      yield [id, name, kind, hits, required, point ? bin.matcher : bin.tuple];
    }
  }
  function diagnostics(group, view) {
    const info = group.diagnostics;
    if (!info?.collected_runs) return;
    const box = el('details', undefined, 'rtl-details');
    box.append(el('summary', 'Pattern diagnostics (optional)'), el('p',
      `Collected in ${info.collected_runs} run(s); not collected in ${info.uncollected_runs} run(s). These counters do not contribute to coverage percentages.`, 'muted'));
    const fields = ['started', 'completed', 'failed', 'expired', 'aborted', 'cleared', 'unfinished_at_close', 'peak_active'];
    const show = () => {
      if (!box.open) return;
      box.removeEventListener('toggle', show);
      const records = info.patterns.map(pattern => {
        const name = pattern.kind === 'trigger' ? 'Sampling trigger' : `${pattern.point}.${pattern.bin}`;
        return ['', name, [name, ...fields.map(field => String(pattern[field]))]];
      });
      table(box, 'diagnostics', view, 'Search patterns', ['Pattern', ...fields.map(field => field.replaceAll('_', ' '))], records, row);
    };
    box.addEventListener('toggle', show);
    detail.append(box);
  }
  function renderGroup(group, view) {
    detail.append(heading(`Functional · ${group.instance}`), back('All covergroups', '#functional'),
      el('p', group.schema.description || 'No covergroup description provided.'),
      el('p', `Coverage acceptance: ${group.covered ? 'accepted' : 'not accepted'}. Group goal: ${group.goal_met ? 'met' : 'not met'}; item goals: ${group.items_goal_met ? 'met' : 'not met'}.`, group.covered ? 'good' : 'bad'),
      el('p', `${pct(group.coverage)} coverage / ${pct(group.goal)} goal · ${group.samples} samples`, 'muted'),
      el('p', `Sampling: ${group.sampling_backend || 'manual'}${group.sampling_fallback ? ' · ' + group.sampling_fallback : ''}`, 'muted'));
    if (group.illegal_hits?.length) detail.append(el('p', `${group.illegal_hits.length} illegal hit(s)`, 'bad'));
    if (group.collection_complete === false) detail.append(el('p', 'Coverage collection is incomplete.', 'bad'));
    diagnostics(group, view);
    for (const [type, label] of [['points', 'Coverpoints'], ['crosses', 'Crosses']]) {
      const items = group[type] || [];
      if (!items.length) continue;
      const definitions = new Map(group.schema[type].map(definition => [definition.name, definition]));
      const entries = items.map((item, index) => {
        const definition = definitions.get(item.name);
        let gaps = 0;
        let illegal = false;
        for (const [, , kind, hits, required] of bins(item, definition, type)) {
          if (kind === 'normal' && hits < required) gaps++;
          if (kind === 'illegal' && hits) illegal = true;
        }
        const issue = illegal || gaps || !item.goal_met;
        return {item, index, definition, gaps, illegal, issue: Boolean(issue)};
      }).sort((a, b) => Number(b.issue) - Number(a.issue) || Number(b.illegal) - Number(a.illegal) ||
                        b.gaps - a.gaps || a.item.name.localeCompare(b.item.name));
      const records = entries.map(entry => [entry.issue ? 'gap' : '',
        `${entry.item.name} ${entry.definition.description || ''} ${itemStatus(entry)}`, entry]);
      detail.append(el('h2', label));
      table(detail, type, view, `Search ${label.toLowerCase()}`, ['Name', 'Meaning', 'Coverage / goal', 'Bins below threshold', 'Status'], records,
        ({item, index, definition, gaps, illegal}) => row([link(item.name, `#${view}/${type}/${index}`),
          definition.description || '—', `${pct(item.coverage)} / ${pct(item.goal)}`, String(gaps), itemStatus({item, illegal})]));
    }
  }
  function itemStatus({item, illegal}) {
    return illegal ? 'Illegal hits' : item.goal_met ? 'Goal met' : 'Goal not met';
  }
  function renderItem(group, item, definition, view, parent, type) {
    detail.append(heading(`${group.instance} · ${type === 'points' ? 'point' : 'cross'} · ${item.name}`),
      back('Back to covergroup', `#${parent}`),
      el('p', definition.description || 'No item description provided.'),
      el('p', `${pct(item.coverage)} coverage / ${pct(item.goal)} goal · ${item.samples} samples`, 'muted'),
      el('p', `${item.gated} gated · ${item.ignored} ignored · ${item.unmatched} unmatched · ${item.unknown || 0} unknown`, 'muted'));
    const records = Array.from(bins(item, definition, type), data => {
      const [, name, kind, hits, required, matcher] = data;
      const status = binStatus(kind, hits, required);
      const result = status === 'illegal' ? 'illegal hit' : status ? 'below threshold' :
        kind === 'normal' ? 'covered' : kind === 'illegal' ? 'not hit' : kind;
      const matchText = JSON.stringify(matcher);
      return [status, `${name} ${kind} ${result} ${matchText}`, {data, result, matchText}];
    }).sort((a, b) => Number(Boolean(b[0])) - Number(Boolean(a[0])) ||
                      Number(b[0] === 'illegal') - Number(a[0] === 'illegal') || a[2].data[1].localeCompare(b[2].data[1]));
    table(detail, 'bins', view, 'Search bins', ['Bin', 'Kind', 'Hits', 'Required hits', 'Status', 'Matcher / definition', 'Run evidence'],
      records, ({data: [id, name, kind, hits, required], result, matchText}) => {
        const evidence = Object.entries(Object.hasOwn(item.provenance || {}, id) ? item.provenance[id] : {});
        let proof = '—';
        if (evidence.length) {
          proof = el('details', undefined, 'bin-evidence');
          proof.append(el('summary', `Show evidence (${evidence.length})`));
          const show = () => {
            if (!proof.open) return;
            proof.removeEventListener('toggle', show);
            for (const [originId, record] of evidence) {
              const origin = group.origins?.[originId];
              proof.append(el('pre', JSON.stringify({run: origin?.run_id || originId, metadata: origin?.metadata || {}, ...record}, null, 2)));
            }
          };
          proof.addEventListener('toggle', show);
        }
        const statusClass = result === 'covered' ? 'good' : result === 'below threshold' || result === 'illegal hit' ? 'bad' : '';
        return row([el('code', name), kind, String(hits), kind === 'normal' ? String(required) : '—',
          el('span', result, statusClass), el('code', matchText), proof]);
      }, true);
  }
  const views = [...document.querySelectorAll('.report-view')];
  const nav = [...document.querySelectorAll('nav a')];
  const scanned = new WeakSet();
  let previous;
  function route(focus) {
    const hash = location.hash.slice(1);
    let view = hash === 'functional' ? 'functional' : ['line', 'rtl-summary', 'coverview', 'lcov'].includes(hash) ? 'line' : 'overview';
    const match = /^(group-(\d+))(?:\/(points|crosses)\/(\d+))?$/.exec(hash);
    if (match) {
      groups ??= JSON.parse(byId('coverage-data').textContent).functional?.groups || [];
      const [, parent, groupIndex, type, itemIndex] = match;
      const group = groups[Number(groupIndex)];
      const item = type && group?.[type]?.[Number(itemIndex)];
      view = 'functional';
      if (group && (!type || item)) {
        view = 'detail';
        if (previous !== hash) {
          detail.replaceChildren();
          if (type) renderItem(group, item, group.schema[type].find(def => def.name === item.name), hash, parent, type);
          else renderGroup(group, hash);
        }
      }
    }
    if (view !== 'detail' && detail.childElementCount) detail.replaceChildren();
    const active = byId(view);
    for (const section of views) section.hidden = section !== active;
    for (const element of nav) {
      if (element.hash === `#${view === 'detail' ? 'functional' : view}`) element.setAttribute('aria-current', 'page');
      else element.removeAttribute('aria-current');
    }
    if (view !== 'detail' && !scanned.has(active)) {
      scanned.add(active);
      CoverageTables.scan(active, view);
    }
    if (focus || match) {
      const target = view === 'line' && hash !== 'line' ? byId(hash) : active.querySelector('h1');
      (target || active).scrollIntoView();
      target?.focus({preventScroll: true});
    }
    previous = hash;
  }
  window.addEventListener('hashchange', () => route(true));
  route(Boolean(location.hash));
})();
