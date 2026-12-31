  // ═══════════════════════════════════════════════════════════════════
  //  X-RAY — the house floor by floor, with what is wrong on it, drawn or
  //  as a list (xray_list.js). A click opens the sheet of an object
  //  (xray_sheet.js)
  //  loadXray · _xrayBands · _renderXray · _renderXrayHouse · _xrayKey
  // ═══════════════════════════════════════════════════════════════════

  // Asked for at each opening and after each scan: what is unavailable is read
  // at that moment. The house on screen stays until the answer comes.
  async loadXray() {
    const root = this.shadowRoot.querySelector('#xray-root');
    if (!root) return;
    const request = this._xrayRequest = (this._xrayRequest || 0) + 1;
    if (!root.querySelector('#xray-house')) {
      root.innerHTML = `<div class="empty-state"><div class="loader" style="margin:0 auto 8px;"></div>${this.t('misc.loading')}</div>`;
    }
    try {
      const view = await this._hass.callWS({ type: 'haca/xray_overview' });
      if (request !== this._xrayRequest) return; // a newer answer is on its way
      this._xrayView = view.ready ? view : null;
      this._forgetXrayInside();
      if (view.ready) {
        this._renderXray(root);
        await this._loadXraySheet();
      } else root.innerHTML = `<div class="empty-state">${_icon('radiology-box-outline', 48)}<p>${this.t('xray.run_scan')}</p></div>`;
    } catch (e) {
      if (request !== this._xrayRequest) return;
      root.innerHTML = `<div class="empty-state">${this.escapeHtml(this.t('misc.error_loading', { error: e?.message || String(e) }))}</div>`;
    }
  }

  // ── What there is to show ───────────────────────────────────────────

  // The house as bands of rooms, in the order of the server: the highest floor
  // first. The rooms without a floor come after, in a band that has no title in
  // a house without floors.
  _xrayBands(view) {
    const bands = new Map(view.floors.map(floor => [floor.id, { ...floor, rooms: [] }]));
    const noFloor = { name: view.floors.length ? this.t('xray.no_floor') : '', rooms: [] };
    for (const area of view.areas) {
      const pills = this._xrayPills(area);
      (bands.get(area.floor) || noFloor).rooms.push({ ...area, pills });
    }
    return [...bands.values(), noFloor].filter(band => band.rooms.length);
  }

  // One pill per device, and one for all the entities that have none.
  _xrayPills(place) {
    const pills = [...place.devices];
    const others = place.others?.state;
    if (others && (others.entities || others.issues)) {
      pills.push({
        id: `others:${place.id || ''}`, others: true, state: others,
        name: this.t('xray.others', { n: others.entities }),
      });
    }
    return pills;
  }

  // Home Assistant expects no room for a service (weather, an online account):
  // kept apart, they do not hide the devices left to place.
  _xrayUnplaced(view) {
    const pills = this._xrayPills(view.unassigned);
    return { devices: pills.filter(pill => !pill.service), services: pills.filter(pill => pill.service) };
  }

  _xrayFilters() {
    const { devices } = this._xrayUnplaced(this._xrayView);
    const all = new Map(); // a device whose entities are in two rooms is in both
    for (const place of [...this._xrayView.areas, this._xrayView.unassigned]) {
      for (const pill of this._xrayPills(place)) all.set(pill.id, pill);
    }
    const count = (filter) => [...all.values()].filter(pill => this._xrayKeeps(pill, filter)).length;
    return [
      ['all', this.t('xray.filter_all'), all.size],
      ['issues', this.t('xray.issues'), count('issues')],
      ['battery', this.t('tabs.batteries'), count('battery')],
      ['no_area', this.t('xray.no_area'), devices.length],
    ];
  }

  _xrayKeeps(pill, filter) {
    if (filter === 'issues') return pill.state.issues > 0 || pill.state.unavailable > 0;
    if (filter === 'battery') return pill.state.battery_level !== null;
    return true;
  }

  // "cuisine" finds "Cuisinière", "etage" finds "Étage".
  _xrayPlain(text) {
    return String(text || '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().trim();
  }

  // ── Drawing ─────────────────────────────────────────────────────────

  // The toolbar is drawn once: a refresh must not take the focus, nor the text,
  // out of the search.
  _renderXray(root) {
    if (!root.querySelector('#xray-house')) {
      const dot = (severity) => `<span class="xray-key"><span class="xray-count ${severity}"></span>${this.t('severity.' + severity)}</span>`;
      const key = (icon, text) => `<span class="xray-key">${_icon(icon, 14)}${text}</span>`;
      root.innerHTML = `
        <div class="xray-bar">
          <div class="segment-bar" id="xray-filters" role="group"></div>
          <div class="segment-bar" id="xray-shapes" role="group">
            <button class="segment-btn" data-xray-shape="house">${_icon('home-outline', 16)} ${this.t('xray.view_house')}</button>
            <button class="segment-btn" data-xray-shape="list">${_icon('view-list', 16)} ${this.t('xray.view_list')}</button>
          </div>
          <input id="xray-search" type="search" autocomplete="off"
            placeholder="${this.escapeHtml(this.t('xray.search'))}" aria-label="${this.escapeHtml(this.t('xray.search'))}">
        </div>
        <div class="xray-legend">
          <span>${this.t('xray.issues')}:</span>${['high', 'medium', 'low'].map(dot).join('')}
          ${key('power-plug-off-outline', this.t('recorder.unavailable_badge'))}
          ${key('battery-alert', this.t('xray.battery'))}
          ${key('pause-circle-outline', this.t('xray.disabled'))}
        </div>
        <div class="xray-split">
          <div id="xray-house"></div>
          <aside class="xray-sheet" hidden></aside>
        </div>`;
      root.querySelector('#xray-search').addEventListener('input', () => this._renderXrayHouse(root));
      root.querySelector('#xray-filters').addEventListener('click', (e) => {
        const chip = e.target.closest('[data-xray-filter]');
        if (!chip) return;
        this._xrayFilter = chip.dataset.xrayFilter;
        this._renderXrayHouse(root);
      });
      root.querySelector('#xray-shapes').addEventListener('click', (e) => {
        const chip = e.target.closest('[data-xray-shape]');
        if (chip) this._setXrayShape(root, chip.dataset.xrayShape);
      });
      root.querySelector('#xray-house').addEventListener('keydown', (e) => {
        if (this._xrayIsList()) this._onXrayTreeKey(root, e);
      });
      // The click only: a filter opens the block too, and is not a choice.
      root.querySelector('#xray-house').addEventListener('click', (e) => {
        if (this._xrayIsList()) {
          this._onXrayTreeClick(root, e);
          return;
        }
        const summary = e.target.closest('summary');
        if (summary) this._xrayServicesOpen = !summary.parentElement.open;
        const object = e.target.closest('[data-xray]');
        if (object) this._openXraySheet(object.dataset.xray);
      });
      root.querySelector('.xray-sheet').addEventListener('click', (e) => this._onXraySheetClick(e));
    }
    root.querySelector('#xray-filters').innerHTML = this._xrayFilters().map(([filter, label, count]) =>
      `<button class="segment-btn" data-xray-filter="${filter}">${label} <span class="xray-number">${count}</span></button>`
    ).join('');
    this._renderXrayHouse(root);
  }

  _renderXrayHouse(root) {
    const view = this._xrayView;
    const filter = this._xrayFilter || 'all';
    const search = this._xrayPlain(root.querySelector('#xray-search').value);
    root.querySelectorAll('[data-xray-filter]').forEach(chip => {
      const active = chip.dataset.xrayFilter === filter;
      chip.classList.toggle('active', active);
      chip.setAttribute('aria-pressed', String(active));
    });

    const list = this._xrayIsList();
    root.querySelectorAll('[data-xray-shape]').forEach(chip => {
      const active = (chip.dataset.xrayShape === 'list') === list;
      chip.classList.toggle('active', active);
      chip.setAttribute('aria-pressed', String(active));
    });

    const narrowed = filter !== 'all' || !!search;
    // The name of a room stands for all it holds.
    const keep = (pills, place) => pills.filter(pill => this._xrayKeeps(pill, filter)
      && (!search || this._xrayPlain(place).includes(search) || this._xrayPlain(pill.name).includes(search)));

    const bands = filter === 'no_area' ? [] : this._xrayBands(view).map(band => ({
      ...band,
      rooms: band.rooms
        .map(room => ({ ...room, pills: keep(room.pills, room.name) }))
        .filter(room => room.pills.length
          || (filter === 'all' && this._xrayPlain(room.name).includes(search))),
    })).filter(band => band.rooms.length);

    const unplaced = this._xrayUnplaced(view);
    const devices = keep(unplaced.devices);
    const services = keep(unplaced.services);
    const block = (title, pills) => `
      <div class="xray-room xray-tray">
        <div class="xray-room-head"><h4>${title}</h4>${this._xrayTotals(pills)}</div>
        ${this._xrayPillList(pills)}
      </div>`;

    // The line the keyboard is on, if it is in the list.
    const at = list && this.shadowRoot.activeElement?.closest?.('#xray-house [role="treeitem"]');
    root.querySelector('#xray-house').innerHTML = [
      view.sources_failed.length
        ? `<div class="xray-partial" role="status">${_icon('alert', 16)}<span>${this.escapeHtml(this.t('xray.partial', { sources: view.sources_failed.join(', ') }))}</span></div>` : '',
      ...(list ? [this._xrayTree(root, this._xrayTreeItems(bands, devices, services), narrowed)] : [
        ...bands.map(band => this._xrayBand(band)),
        devices.length ? block(this.t('xray.no_area'), devices) : '',
        services.length ? `
          <details class="xray-room xray-tray" ${narrowed || this._xrayServicesOpen ? 'open' : ''}>
            <summary><h4>${this.t('xray.services')} <span class="xray-number">${services.length}</span></h4> ${this._xrayTotals(services)}</summary>
            ${this._xrayPillList(services)}
          </details>` : '',
      ]),
      !bands.length && !devices.length && !services.length
        ? `<div class="empty-state">${this.t('xray.nothing')}</div>` : '',
    ].join('');
    if (at) this._focusXrayItem(root, at.dataset.path);
    else if (list) this._placeXrayTab(root);
    this._markXrayLinks(root);
  }

  // The name of a floor or a room, which opens its sheet.
  _xrayTitle(place) {
    if (!place.id) return this.escapeHtml(place.name);
    return `<button class="xray-link" data-xray="${this.escapeHtml(place.id)}">${this.escapeHtml(place.name)}</button>`;
  }

  _xrayBand(band) {
    const rooms = band.rooms.map(room => {
      // A room takes a width that goes with what it holds.
      const size = Math.min(room.pills.length, 16);
      return `
        <div class="xray-room ${this._xrayTotal(room.pills).severity || ''}" style="flex:${1 + size} 1 ${200 + 30 * size}px;">
          <div class="xray-room-head"><h4>${this._xrayTitle(room)}</h4>${this._xrayTotals(room.pills)}</div>
          ${this._xrayPillList(room.pills)}
        </div>`;
    }).join('');
    const title = this._xrayTitle(band);
    return `
      <section class="xray-floor ${title ? '' : 'untitled'}">
        ${title && `<h3>${title}</h3>`}
        <div class="xray-rooms">${rooms}</div>
      </section>`;
  }

  _xrayPillList(pills) {
    return `<ul class="xray-pills">${pills.map(pill => `<li>${this._xrayPill(pill)}</li>`).join('')}</ul>`;
  }

  // The level is the one of the weakest battery, and only when it is low: that
  // of a good one is said on its device.
  _xrayTotal(pills) {
    const order = ['low', 'medium', 'high'];
    const total = { entities: 0, issues: 0, unavailable: 0, severity: null, battery: null, battery_level: null };
    for (const { state } of pills) {
      for (const key of ['entities', 'issues', 'unavailable']) total[key] += state[key];
      for (const key of ['severity', 'battery']) {
        if (order.indexOf(state[key]) > order.indexOf(total[key])) total[key] = state[key];
      }
      if (state.battery) total.battery_level = Math.min(total.battery_level ?? 100, state.battery_level);
    }
    return total;
  }

  // The marks of a block, for the pills it shows.
  _xrayTotals(pills) {
    const { words, marks } = this._xrayMarks(this._xrayTotal(pills));
    return marks && `<span class="xray-marks" role="img" title="${this.escapeHtml(words)}" aria-label="${this.escapeHtml(words)}">${marks}</span>`;
  }

  // The marks of a state, and the same in words, for the tooltip and for those
  // who do not see them.
  _xrayMarks(state, disabled = false) {
    const words = [];
    const marks = [];
    if (state.issues) {
      const severity = state.severity ? ` (${this.t('severity.' + state.severity)})` : '';
      words.push(`${this.t('xray.issues')}: ${state.issues}${severity}`);
      marks.push(`<span class="xray-count ${state.severity || 'low'}">${Number(state.issues)}</span>`);
    }
    if (state.unavailable) {
      const share = `${Number(state.unavailable)}/${Number(state.entities)}`;
      words.push(`${this.t('recorder.unavailable_badge')}: ${share}`);
      // Without a number, nothing in it answers any more.
      marks.push(_icon('power-plug-off-outline', 14) + (state.unavailable < state.entities ? `<small>${share}</small>` : ''));
    }
    if (state.battery_level !== null) {
      const level = new Intl.NumberFormat(this._language, { style: 'percent' }).format(state.battery_level / 100);
      words.push(state.battery ? `${this.t('xray.battery')} (${level})` : this.t('xray.battery_level', { level }));
      marks.push(`<span class="xray-battery ${state.battery || ''}">${_icon(state.battery ? 'battery-alert' : 'battery', 14)}<small>${level}</small></span>`);
    }
    if (disabled) {
      words.push(this.t('xray.disabled'));
      marks.push(_icon('pause-circle-outline', 14));
    }
    return { words: words.join(' · '), marks: marks.join('') };
  }

  _xrayPill(pill) {
    const { state } = pill;
    const { words, marks } = this._xrayMarks(state, pill.disabled);
    const gone = pill.disabled || (state.entities > 0 && state.unavailable === state.entities);
    const label = this.escapeHtml(words ? `${pill.name} — ${words}` : pill.name);
    const attributes = `class="xray-pill ${state.severity || ''} ${gone ? 'gone' : ''}" title="${label}" aria-label="${label}"`;
    return `<button data-xray="${this.escapeHtml(pill.id)}" ${attributes}><span class="xray-name">${this.escapeHtml(pill.name)}</span>${marks}</button>`;
  }

  // ── Keyboard ────────────────────────────────────────────────────────

  // "/" goes to the search and Escape closes the sheet, here and on the map,
  // unless something is being typed or a window is open.
  _xrayKey(event) {
    if (!['/', 'Escape'].includes(event.key) || event.ctrlKey || event.metaKey || event.altKey) return;
    const field = { xray: '#xray-search', carte: '#graph-search' }[this._activeTab];
    if (!field || document.querySelector('.haca-modal')) return;
    const from = event.composedPath()[0];
    if (from?.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(from?.tagName || '')) return;
    if (event.key === 'Escape') {
      if (this._xraySheet) this._closeXraySheet();
      return;
    }
    const search = this.shadowRoot.querySelector(field);
    if (!search) return;
    event.preventDefault();
    search.focus();
    search.select();
  }
