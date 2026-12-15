(() => {
  // The embedded JSON stays unparsed until the user enters a functional detail.
  let groups, cases;
  const contributions = new Map();
  const targets = [];
  function loadDetails() {
    if (groups) return;
    const data = JSON.parse(byId('coverage-data').textContent);
    groups = data.functional?.groups || [];
    cases = data.test_cases || [];
    for (const [id, info] of (data.evidence || []).entries()) {
      const group = groups[info.group];
      const item = group[info.kind][info.index];
      item.evidence = {...info, id};
      targets.push({item, group, href: `#group-${info.group}/${info.kind}/${info.index}`});
    }
    const origins = new Map();
    groups.forEach(group => {
      const items = {};
      for (const kind of ['points', 'crosses']) {
        items[kind] = new Map((group[kind] || []).map(item => [item.name, targets[item.evidence.id]]));
      }
      for (const origin of Object.keys(group.origins || {})) origins.set(origin, items);
    });
    cases.forEach((test, index) => {
      const totals = new Map();
      for (const [origin, kind, name, bin, count] of test.hits) {
        const target = origins.get(origin)[kind].get(name);
        if (!totals.has(target)) totals.set(target, new Map());
        const hits = totals.get(target);
        if (!hits.has(bin)) hits.set(bin, {target, kind, bin, count: 0});
        hits.get(bin).count += count;
      }
      test.hits = [];
      for (const [target, hits] of totals) {
        if (!contributions.has(target.item)) contributions.set(target.item, new Map());
        const bins = contributions.get(target.item);
        for (const hit of hits.values()) {
          test.hits.push(hit);
          if (!bins.has(hit.bin)) bins.set(hit.bin, []);
          bins.get(hit.bin).push({index, count: hit.count});
        }
      }
    });
  }
  // Only materialize the selected row or column, using the detail views' hit index.
  function lookupData(itemId, testId) {
    loadDetails();
    const tests = [], items = [];
    function add({item, group, href}, index, bin, count) {
      const test = cases[index], info = item.evidence;
      tests[index] ??= [test.nodeid, test.status, `#case-${index}`];
      const row = items[info.id] ??= {group: group.instance, name: item.name, kind: info.kind,
        href, gap: info.gap, cells: {}};
      const [passed, state, required, name] = info.bins[bin];
      const total = item.counts[bin];
      (row.cells[index] ??= []).push([name, count, total, required, count === total, state, passed, bin]);
    }
    if (testId != null) {
      for (const hit of cases[testId]?.hits || []) add(hit.target, testId, hit.bin, hit.count);
    } else {
      const target = targets[itemId];
      for (const [bin, hits] of contributions.get(target?.item) || []) {
        for (const {index, count} of hits) add(target, index, bin, count);
      }
    }
    return [tests, items];
  }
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
    if (key === 'contributors') {
      mode.remove(0);
      for (const status of new Set(records.map(row => row[0]))) mode.add(new Option(status, status));
      mode.value = 'all';
    } else mode.value = records.some(([status]) => status) ? 'gaps' : 'all';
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
  function verdict(status) {
    const tone = status === 'PASS' ? 'good' : ['ERROR', 'FAIL'].includes(status) ? 'bad' :
      ['UNCERTAIN', 'XPASS'].includes(status) ? 'warn' : 'muted';
    return el('span', status, `verdict ${tone}`);
  }
  function caseLink(index) {
    const test = cases[index];
    const node = el('span');
    node.append(link(test.nodeid, `#case-${index}`), ' ', verdict(test.status));
    return node;
  }
  function renderCase(test, view) {
    detail.append(heading(test.nodeid), back('All test cases', '#cases'), verdict(test.status),
      el('p', test.detail || ''));
    if (test.checks?.length) {
      detail.append(el('h2', 'Checks'));
      for (const check of test.checks) detail.append(el('p',
        `${check.name} · ${check.passed} passed · ${check.failed} failed ${check.message || ''}`,
        check.failed ? 'bad' : 'good'));
    }
    if (test.hits.length) detail.append(link('Look up covered items', `#matrix?case=${view.slice(5)}`));
    detail.append(el('h2', 'Observed bins'));
    const records = test.hits.map(hit => ['', `${hit.target.group.instance} ${hit.target.item.name} ${hit.bin}`, hit]);
    if (!records.length) return detail.append(el('p', 'No linked normal-bin hits.', 'muted'));
    table(detail, 'contributions', view, 'Search contributions', ['Name', 'Covergroup', 'Type', 'Bin', 'Hits', 'Contribution'], records,
      ({target, kind, bin, count}) => row([link(target.item.name, target.href), target.group.instance,
        kind === 'points' ? 'Point' : 'Cross', link(bin, `${target.href}?bin=${encodeURIComponent(bin)}`), String(count),
        target.item.counts[bin] === count ? 'Unique' : '']));
  }
  function renderContributors(item, view) {
    const byCase = new Map();
    for (const [bin, hits] of contributions.get(item) || []) {
      for (const {index, count} of hits) {
        if (!byCase.has(index)) byCase.set(index, {index, bins: [], count: 0});
        const entry = byCase.get(index);
        entry.bins.push(bin);
        entry.count += count;
      }
    }
    const records = Array.from(byCase.values(), entry => {
      const test = cases[entry.index];
      return [test.status, `${test.nodeid} ${test.status} ${entry.bins.join(', ')}`, entry];
    });
    detail.append(el('h2', 'Contributing test cases'));
    if (!records.length) detail.append(el('p', 'No linked normal-bin hits.', 'muted'));
    else {
      detail.append(link('Look up contributing tests', `#matrix?item=${item.evidence.id}`));
      table(detail, 'contributors', view, 'Search cases or bins', ['Test case', 'Bins hit', 'Hits'], records,
        ({index, bins, count}) => row([caseLink(index), bins.slice(0, 5).join(', ') +
          (bins.length > 5 ? ` … (+${bins.length - 5})` : ''), String(count)]));
    }
    detail.append(el('h2', 'Bins'));
  }
  function renderItem(group, item, definition, view, parent, type) {
    detail.append(heading(`${group.instance} · ${type === 'points' ? 'point' : 'cross'} · ${item.name}`),
      back('Back to covergroup', `#${parent}`),
      el('p', definition.description || 'No item description provided.'),
      el('p', `${pct(item.coverage)} coverage / ${pct(item.goal)} goal · ${item.samples} samples`, 'muted'),
      el('p', `Passing-only coverage: ${item.evidence?.passing == null ? '—' : pct(item.evidence.passing)}`),
      el('p', `${item.gated} gated · ${item.ignored} ignored · ${item.unmatched} unmatched · ${item.unknown || 0} unknown`, 'muted'));
    renderContributors(item, view);
    const records = Array.from(bins(item, definition, type), data => {
      const [, name, kind, hits, required, matcher] = data;
      const status = binStatus(kind, hits, required);
      const result = status === 'illegal' ? 'illegal hit' : status ? 'below threshold' :
        kind === 'normal' ? 'covered' : kind === 'illegal' ? 'not hit' : kind;
      const matchText = JSON.stringify(matcher);
      const info = Object.hasOwn(item.evidence?.bins || {}, data[0]) ? item.evidence.bins[data[0]] : null;
      const support = info ? `${info[0] ?? '—'} · ${info[1]}` : '—';
      return [status, `${name} ${kind} ${result} ${support} ${matchText}`, {data, result, matchText, support}];
    }).sort((a, b) => Number(Boolean(b[0])) - Number(Boolean(a[0])) ||
                      Number(b[0] === 'illegal') - Number(a[0] === 'illegal') || a[2].data[1].localeCompare(b[2].data[1]));
    table(detail, 'bins', view, 'Search bins', ['Bin', 'Kind', 'Hits', 'Required hits', 'Status', 'PASS hits / evidence', 'Matcher / definition', 'Run evidence'],
      records, ({data: [id, name, kind, hits, required], result, matchText, support}) => {
        const evidence = Object.entries(Object.hasOwn(item.provenance || {}, id) ? item.provenance[id] : {});
        const proof = el('div');
        if (evidence.length) {
          const raw = el('details', undefined, 'bin-evidence');
          raw.append(el('summary', `Show evidence (${evidence.length})`));
          const show = () => {
            if (!raw.open) return;
            raw.removeEventListener('toggle', show);
            for (const [originId, record] of evidence) {
              const origin = group.origins?.[originId];
              raw.append(el('pre', JSON.stringify({run: origin?.run_id || originId, metadata: origin?.metadata || {}, ...record}, null, 2)));
            }
          };
          raw.addEventListener('toggle', show);
          proof.append(raw);
        }
        const hitsByCase = contributions.get(item)?.get(id);
        if (hitsByCase) {
          const linked = el('details');
          linked.append(el('summary', `Test cases (${hitsByCase.length})`));
          linked.addEventListener('toggle', () => {
            if (!linked.open || linked.childElementCount > 1) return;
            for (const {index, count} of hitsByCase) {
              const line = el('p');
              line.append(caseLink(index), ` × ${count}`);
              linked.append(line);
            }
          });
          proof.prepend(linked);
        }
        if (!proof.childElementCount) proof.append('—');
        const statusClass = result === 'covered' ? 'good' : result === 'below threshold' || result === 'illegal hit' ? 'bad' : '';
        return row([el('code', name), kind, String(hits), kind === 'normal' ? String(required) : '—',
          el('span', result, statusClass), support, el('code', matchText), proof]);
      }, true);
  }
  const views = [...document.querySelectorAll('.report-view')];
  const nav = [...document.querySelectorAll('nav a')];
  const scanned = new WeakSet();
  let previous;
  function route(focus) {
    const [hash, query] = location.hash.slice(1).split('?');
    const params = new URLSearchParams(query);
    let view = ['functional', 'cases', 'points', 'matrix', 'gaps', 'plan'].includes(hash) ? hash :
      ['line', 'rtl-summary', 'coverview', 'lcov'].includes(hash) ? 'line' : 'overview';
    const caseMatch = /^case-(\d+)$/.exec(hash);
    if (caseMatch) {
      loadDetails();
      const test = cases[Number(caseMatch[1])];
      view = test ? 'detail' : 'cases';
      if (test && previous !== hash) {
        detail.replaceChildren();
        renderCase(test, hash);
      }
    }
    const match = /^(group-(\d+))(?:\/(points|crosses)\/(\d+))?$/.exec(hash);
    if (match) {
      loadDetails();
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
    const section = view !== 'detail' ? view : caseMatch ? 'cases' : match[3] ? 'points' : 'functional';
    const inside = !['overview', 'line'].includes(section);
    document.querySelector('.subnav').hidden = !inside;
    for (const element of nav) {
      const selected = inside && !element.closest('.subnav') ? 'points' : section;
      if (element.dataset.view === selected) element.setAttribute('aria-current', 'page');
      else element.removeAttribute('aria-current');
    }
    if (view !== 'detail' && !scanned.has(active)) {
      scanned.add(active);
      CoverageTables.scan(active, view);
    }
    if (view === 'matrix') CoverageMatrix.show(active, params, lookupData);
    else if (view === 'cases' || view === 'gaps') CoverageTables.apply(active, params);
    if (focus || match) {
      const target = view === 'line' && hash !== 'line' ? byId(hash) : active.querySelector('h1');
      (target || active).scrollIntoView();
      target?.focus({preventScroll: true});
    }
    if (view === 'detail' && params.has('bin')) CoverageTables.apply(active, params);
    previous = hash;
  }
  window.addEventListener('hashchange', () => route(true));
  route(Boolean(location.hash));
})();
