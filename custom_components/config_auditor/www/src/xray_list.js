  // ═══════════════════════════════════════════════════════════════════
  //  THE HOUSE AS A LIST — the same filters, the same objects, as a tree
  //  one goes through with the arrows: floor, room, device, entities
  //  _xrayTree · _onXrayTreeKey · _onXrayTreeClick · _focusXrayItem
  // ═══════════════════════════════════════════════════════════════════

  _xrayIsList() {
    if (this._xrayShape === undefined) {
      try { this._xrayShape = localStorage.getItem('haca_xray_view'); } catch (_) { /* the house */ }
    }
    return this._xrayShape === 'list';
  }

  _setXrayShape(root, shape) {
    this._xrayShape = shape;
    try { localStorage.setItem('haca_xray_view', shape); } catch (_) { /* not remembered */ }
    this._renderXrayHouse(root);
  }

  // ── What is in it ───────────────────────────────────────────────────

  // `path` names a line: a device whose entities are in two rooms has two.
  // `key` is the object it opens; "No area" is none.
  _xrayTreeItems(bands, devices, services) {
    const marks = (pills) => this._xrayMarks(this._xrayTotal(pills));
    const pill = (one, path) => ({
      path: `${path}/${one.id}`, key: one.id, name: one.name, marks: this._xrayMarks(one.state, one.disabled), holds: true,
    });
    const room = (one) => ({
      path: one.id, key: one.id, name: one.name, marks: marks(one.pills),
      children: one.pills.map(child => pill(child, one.id)),
    });
    const block = (path, name, pills) => ({
      path, key: null, name, marks: marks(pills), children: pills.map(child => pill(child, path)),
    });
    return [
      ...bands.flatMap(band => band.name ? [{
        path: band.id || 'no_floor', key: band.id || null, name: band.name, open: true,
        marks: marks(band.rooms.flatMap(one => one.pills)), children: band.rooms.map(room),
      }] : band.rooms.map(room)),
      ...(devices.length ? [block('no_area', this.t('xray.no_area'), devices)] : []),
      ...(services.length ? [block('services', this.t('xray.services'), services)] : []),
    ];
  }

  // The entities of a device, asked for when it is opened. Those of the previous
  // answer stay until the new ones are there.
  _xrayInside(root, key) {
    const { now, before } = this._xrayHeld ??= { now: new Map(), before: new Map() };
    if (!now.has(key)) {
      now.set(key, before.get(key));
      this._hass.callWS({ type: 'haca/xray_node', node: key })
        .then(found => found.contents.entities)
        .catch(error => (error?.code === 'not_found' ? [] : { error }))
        .then(entities => {
          if (this._xrayHeld.now !== now) return; // the house was read again since
          now.set(key, entities);
          if (this._xrayIsList()) this._renderXrayHouse(root);
        });
    }
    return now.get(key);
  }

  // The house was read again: what its devices hold is to be, too.
  _forgetXrayInside() {
    this._xrayHeld = { now: new Map(), before: this._xrayHeld?.now || new Map() };
  }

  // Under a filter or a search, the rooms are open: what was looked for is in
  // them. What is opened or closed there is remembered apart.
  _xrayFoldKey(path, narrowed) {
    return `${narrowed ? 'narrowed' : 'all'}|${path}`;
  }

  // ── Drawing ─────────────────────────────────────────────────────────

  _xrayTree(root, items, narrowed) {
    this._xrayNarrowed = narrowed;
    return !items.length ? '' : `<ul class="xray-tree" role="tree" aria-label="${this.escapeHtml(this.t('tabs.xray'))}">${
      items.map(item => this._xrayTreeItem(root, item, 1)).join('')}</ul>`;
  }

  _xrayTreeItem(root, item, level) {
    const esc = (text) => this.escapeHtml(text);
    const chosen = this._xrayUnfolded?.get(this._xrayFoldKey(item.path, this._xrayNarrowed));
    const wanted = chosen ?? !!(item.open || (this._xrayNarrowed && item.children));
    let inside = item.children;
    if (item.holds) inside = wanted ? this._xrayInside(root, item.key) : this._xrayHeld?.now.get(item.key);
    // Known to hold nothing, it does not open.
    const folds = item.holds ? !(Array.isArray(inside) && !inside.length) : !!inside?.length;
    const open = folds && wanted;
    const { words, marks } = item.marks;
    let body = '';
    if (open && Array.isArray(inside)) {
      body = inside.map(child => this._xrayTreeItem(root, item.holds ? {
        path: `${item.path}/${child.id}`, key: child.id, name: child.name, id: child.id,
        marks: this._xrayMarks(child.state, child.disabled),
      } : child, level + 1)).join('');
    } else if (open) {
      const text = inside?.error
        ? this.t('misc.error_loading', { error: inside.error.message || String(inside.error) }) : this.t('misc.loading');
      body = `<li role="none" class="xray-tree-note">${esc(text)}</li>`;
    }
    return `
      <li role="treeitem" tabindex="-1" aria-level="${level}" ${folds ? `aria-expanded="${open}"` : ''}
        data-path="${esc(item.path)}" aria-label="${esc(words ? `${item.name} — ${words}` : item.name)}">
        <div class="xray-row" ${item.key ? `data-xray="${esc(item.key)}"` : ''} title="${esc(words)}">
          <span class="xray-fold">${folds ? _icon('chevron-right', 16) : ''}</span>
          <span class="xray-row-name">${esc(item.name)}</span>
          ${item.id ? `<code class="xray-id">${esc(item.id)}</code>` : ''}
          ${marks ? `<span class="xray-marks">${marks}</span>` : ''}
        </div>
        ${open ? `<ul role="group">${body}</ul>` : ''}
      </li>`;
  }

  // ── Going through it ────────────────────────────────────────────────

  _xrayTreeLines(root) {
    return [...root.querySelectorAll('#xray-house [role="treeitem"]')];
  }

  // One line at a time is reached with Tab: the last one gone to, or the first.
  _placeXrayTab(root) {
    const lines = this._xrayTreeLines(root);
    const at = lines.find(line => line.dataset.path === this._xrayAt) || lines[0];
    lines.forEach(line => { line.tabIndex = line === at ? 0 : -1; });
    return at;
  }

  _focusXrayItem(root, path) {
    this._xrayAt = path;
    const at = this._placeXrayTab(root);
    at?.focus({ preventScroll: true });
    at?.querySelector('.xray-row').scrollIntoView({ block: 'nearest' });
  }

  _foldXrayItem(root, line, open) {
    this._xrayUnfolded ??= new Map();
    this._xrayUnfolded.set(this._xrayFoldKey(line.dataset.path, this._xrayNarrowed), open);
    this._xrayAt = line.dataset.path;
    this._renderXrayHouse(root);
    this._focusXrayItem(root, this._xrayAt);
  }

  // Anywhere on a line: opens it with its sheet, or closes it. The arrow leaves
  // the sheet as it is.
  _onXrayTreeClick(root, event) {
    const line = event.target.closest('[role="treeitem"]');
    if (!line) return;
    this._xrayAt = line.dataset.path;
    this._placeXrayTab(root);
    const key = line.querySelector('.xray-row').dataset.xray;
    const expanded = line.getAttribute('aria-expanded'); // null when it holds nothing
    const arrow = event.target.closest('.xray-fold');
    if (expanded) this._foldXrayItem(root, line, expanded === 'false');
    if (key && expanded !== 'true' && !arrow) this._openXraySheet(key);
  }

  // The keys of a tree, as everywhere: up and down from line to line, right
  // opens then goes in, left closes then goes out, Enter opens the sheet.
  _onXrayTreeKey(root, event) {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    const line = event.target.closest('[role="treeitem"]');
    if (!line) return;
    const lines = this._xrayTreeLines(root);
    const at = lines.indexOf(line);
    const expanded = line.getAttribute('aria-expanded'); // null when it holds nothing
    const go = (to) => { if (to) this._focusXrayItem(root, to.dataset.path); };
    const actions = {
      ArrowDown: () => go(lines[at + 1]),
      ArrowUp: () => go(lines[at - 1]),
      Home: () => go(lines[0]),
      End: () => go(lines[lines.length - 1]),
      ArrowRight: () => {
        if (expanded === 'false') this._foldXrayItem(root, line, true);
        else if (expanded === 'true') go(line.querySelector('[role="treeitem"]'));
      },
      ArrowLeft: () => {
        if (expanded === 'true') this._foldXrayItem(root, line, false);
        else go(line.parentElement.closest('[role="treeitem"]'));
      },
      Enter: () => {
        const key = line.querySelector('.xray-row').dataset.xray;
        this._xrayAt = line.dataset.path;
        if (key) this._openXraySheet(key);
        else if (expanded) this._foldXrayItem(root, line, expanded !== 'true');
      },
    };
    actions[' '] = actions.Enter;
    if (!actions[event.key]) return;
    event.preventDefault();
    actions[event.key]();
  }

  // Opens the lines that lead to a pill, when one comes from an issue.
  _revealInXrayTree(root, place) {
    if (this._xrayTreeLines(root).some(line => line.querySelector('.xray-row').dataset.xray === place)) return;
    const view = this._xrayView;
    const area = view.areas.find(one => one.id === place || this._xrayPills(one).some(pill => pill.id === place));
    const { devices, services } = this._xrayUnplaced(view);
    const has = (pills) => pills.some(pill => pill.id === place);
    const paths = area ? [area.floor || 'no_floor', area.id] : has(devices) ? ['no_area'] : has(services) ? ['services'] : [];
    if (!paths.length) return;
    this._xrayUnfolded ??= new Map();
    for (const path of paths) this._xrayUnfolded.set(this._xrayFoldKey(path, this._xrayNarrowed), true);
    this._renderXrayHouse(root);
  }
