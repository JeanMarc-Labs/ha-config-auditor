  // ═══════════════════════════════════════════════════════════════════
  //  THE SHEET OF ONE OBJECT — beside the house or the map: where it is,
  //  who uses it, what it uses, its issues, and what breaks if it goes
  //  _showInXray · _openXraySheet · _loadXraySheet · _closeXraySheet
  // ═══════════════════════════════════════════════════════════════════

  // ── Opening and closing ─────────────────────────────────────────────

  // The object an issue is about, as the server names it. A file has none.
  _xrayNodeOf(issue) {
    const id = issue.entity_id || '';
    return id.includes('.') && !id.startsWith('file.') ? id : null;
  }

  // The house and the map each have a sheet, on the same object: what is open in
  // one is open in the other. Here, the one of the tab that is open.
  _xrayHost() {
    return this.shadowRoot.querySelector(this._activeTab === 'carte' ? '#graph-root' : '#xray-root');
  }

  // From the card of an issue. The whole house is shown, or a filter could hide
  // the object.
  _showInXray(key) {
    this._xrayFilter = 'all';
    const search = this.shadowRoot.querySelector('#xray-search');
    if (search) search.value = '';
    this._xraySheet = { key, trail: [], focus: true, centre: true };
    this.switchTab('xray'); // draws the house, then the sheet
  }

  // `trail` holds the objects gone through, for the way back.
  _openXraySheet(key, trail = []) {
    this._xraySheet = { key, trail, focus: true };
    return this._loadXraySheet();
  }

  _closeXraySheet() {
    const root = this._xrayHost();
    const sheet = root?.querySelector('.xray-sheet');
    const place = this._xraySheet?.found?.place;
    this._xraySheet = null;
    this._xraySheetRequest = (this._xraySheetRequest || 0) + 1; // an answer on its way comes too late
    if (!sheet) return;
    this._foldXraySheet(root, sheet, true);
    this._markXraySheet(root);
    if (this._activeTab === 'carte') return;
    if (this._xrayIsList()) {
      this._focusXrayItem(root, this._xrayAt);
      return;
    }
    // An id can hold any character: compared, not put in a selector.
    [...root.querySelectorAll('#xray-house [data-xray]')]
      .find(el => el.dataset.xray === place)?.focus({ preventScroll: true });
  }

  _foldXraySheet(root, sheet, hidden) {
    sheet.hidden = hidden;
    root.querySelector('.xray-split').classList.toggle('open', !hidden);
    if (hidden) {
      sheet.innerHTML = '';
      sheet._drawn = null;
    }
  }

  // Asked for again with the house or the map: after a scan, or an issue ignored.
  async _loadXraySheet() {
    const root = this._xrayHost();
    const sheet = root?.querySelector('.xray-sheet');
    const asked = this._xraySheet;
    if (!sheet) return;
    if (!asked) {
      if (sheet.hidden) return;
      this._foldXraySheet(root, sheet, true); // closed from the other view
      this._markXraySheet(root);
      return;
    }
    const request = this._xraySheetRequest = (this._xraySheetRequest || 0) + 1;
    if (sheet.hidden) {
      this._foldXraySheet(root, sheet, false);
      sheet.innerHTML = `<div class="empty-state"><div class="loader" style="margin:0 auto 8px;"></div>${this.t('misc.loading')}</div>`;
    }
    let error = null;
    asked.found = await this._hass.callWS({ type: 'haca/xray_node', node: asked.key })
      .catch(e => { error = e || {}; return null; });
    if (request !== this._xraySheetRequest) return; // closed, or another object opened
    this._renderXraySheet(sheet, asked, error);
    this._markXraySheet(root, asked);
    asked.focus = asked.centre = false;
  }

  _markXraySheet(root, asked = null) {
    if (this._activeTab === 'carte') this._markGraphNode(!!asked?.focus);
    else this._markXrayLinks(root, asked);
  }

  // ── The house, seen from the object ─────────────────────────────────

  // The object is marked, or where it is: an entity has a line in the list only.
  // What it is linked to is outlined.
  // `asked` when it has just been opened: it is brought into view.
  _markXrayLinks(root, asked = null) {
    const { place = null, linked = [] } = this._xraySheet?.found || {};
    if (asked?.centre && place && this._xrayIsList()) this._revealInXrayTree(root, place);
    const around = new Set(linked);
    const objects = [...root.querySelectorAll('#xray-house [data-xray]')];
    const at = objects.some(el => el.dataset.xray === this._xraySheet?.key) ? this._xraySheet.key : place;
    let current = null;
    let first = null;
    objects.forEach(el => {
      const here = el.dataset.xray === at;
      const near = around.has(el.dataset.xray);
      el.classList.toggle('current', here);
      el.classList.toggle('linked', near);
      if (here) el.setAttribute('aria-current', 'true');
      else el.removeAttribute('aria-current');
      if (here) current ??= el;
      if (near) first ??= el;
    });
    if (!asked?.focus) return;
    // An automation is in no room, most of the time: what it acts on, then.
    const target = current || (asked.centre ? first || root : null);
    const services = target?.closest('details');
    if (services) services.open = true;
    const covered = window.innerWidth < 1000; // the sheet is over the lower half
    target?.scrollIntoView({
      behavior: 'smooth',
      block: target === root || covered ? 'start' : (asked.centre ? 'center' : 'nearest'),
    });
  }

  // ── Drawing ─────────────────────────────────────────────────────────

  // The groups of a list, in this order.
  _xrayTypes() {
    return {
      automation: ['robot', this.t('tabs.automations')],
      script: ['script-text', this.t('tabs.scripts')],
      scene: ['palette', this.t('tabs.scenes')],
      blueprint: ['blueprint', this.t('tabs.blueprints')],
      dashboard: ['view-dashboard-outline', this.t('tabs.dashboards')],
      floor: ['layers-outline', this.t('xray.floors')],
      area: ['texture-box', this.t('xray.areas')],
      label: ['label-outline', this.t('xray.labels')],
      device: ['devices', this.t('filter_type.device')],
      group: ['google-circles-communities', this.t('issue_types.categories.groups')],
      entity: ['shape-outline', this.t('tabs.entities')],
    };
  }

  // Drawn only when the answer has changed: a refresh takes neither the focus,
  // nor the place in the list, nor a card on its way out.
  _renderXraySheet(sheet, asked, error) {
    const { key, trail, found, focus } = asked;
    const drawn = JSON.stringify([key, trail.length, found, error?.code]);
    if (sheet._drawn !== drawn) {
      const top = sheet._key === key ? sheet.scrollTop : 0;
      sheet.innerHTML = found ? this._xraySheetHtml(found, trail) : `
        ${this._xraySheetHead(this.escapeHtml(key), trail)}
        <p class="xray-where">${error?.code === 'not_found' ? this.t('xray.not_found')
          : this.escapeHtml(this.t('misc.error_loading', { error: error?.message || String(error) }))}</p>`;
      sheet.setAttribute('aria-label', found ? this._xraySheetName(found) : key);
      sheet._drawn = drawn;
      sheet._key = key;
      if (found) this._fillXrayIssues(sheet, found);
      sheet.scrollTop = top;
    }
    if (focus) sheet.querySelector('h3').focus({ preventScroll: true });
  }

  _xraySheetName({ node, state }) {
    return node.type === 'others' ? this.t('xray.others', { n: state.entities }) : node.name;
  }

  // `title` is HTML already.
  _xraySheetHead(title, trail) {
    const button = (action, icon, label) =>
      `<button class="xray-tool" data-xray-do="${action}" title="${label}" aria-label="${label}">${_icon(icon, 18)}</button>`;
    return `
      <div class="xray-sheet-head">
        ${trail.length ? button('back', 'chevron-left', this.t('pagination.prev')) : ''}
        <h3 tabindex="-1">${title}</h3>
        ${button('close', 'close', this.t('actions.close'))}
      </div>`;
  }

  _xraySheetHtml(found, trail) {
    const { node, state, contents, impact } = found;
    const esc = (text) => this.escapeHtml(text);
    const [icon] = this._xrayTypes()[node.type] || ['shape-outline'];
    const link = (one) => `<button class="xray-link" data-xray="${esc(one.id)}">${esc(one.name)}</button>`;
    const { words } = this._xrayMarks(state, node.disabled);
    const isEntity = !node.id.includes(':');
    const inside = [...contents.areas, ...contents.devices, ...contents.entities];
    // What is set to act on something says so even when it reaches nothing.
    const acts = ['automation', 'script', 'scene', 'dashboard', 'group'].includes(node.type);
    const partial = [
      found.sources_failed.length && this.t('xray.partial', { sources: found.sources_failed.join(', ') }),
      found.sources_excluded.length && this.t('xray.excluded', {
        sources: found.sources_excluded.map(source => this.t('tabs.' + source)).join(', '),
      }),
    ].filter(Boolean);

    return `
      ${this._xraySheetHead(`${_icon(icon, 18)} ${esc(this._xraySheetName(found))}`, trail)}
      ${isEntity ? `<code class="xray-id">${esc(node.id)}</code>` : ''}
      <div class="xray-where">
        ${[node.device, node.area, node.floor].filter(Boolean).map(link).join(' · ')}
        ${node.labels.map(label => `<span class="xray-by">${_icon('label-outline', 12)}${link(label)}</span>`).join('')}
      </div>
      ${node.missing ? `<p class="xray-where"><span class="xray-tag missing">${this.t('xray.missing')}</span></p>` : ''}
      ${words ? `<p class="xray-where">${esc(words)}</p>` : ''}
      ${this._xrayOpenButton(node)}
      ${node.type === 'device' && !node.missing
        ? `<button class="xray-open" data-xray-do="replace">${_icon('swap-horizontal', 14)} ${this.t('replace.button')}</button>` : ''}
      ${partial.map(text => `<div class="xray-partial" role="status">${_icon('alert', 16)}<span>${esc(text)}</span></div>`).join('')}
      ${node.type === 'others' ? '' : this._xraySection('used_by', this.t('xray.used_by'), found.who_uses.length, this._xrayLines(found.who_uses, '→'))}
      ${acts || found.reaches.length ? this._xraySection('uses', this.t('xray.uses'), found.reaches.length, this._xrayLines(found.reaches, '←')) : ''}
      ${inside.length ? this._xraySection('contents', this.t('xray.contents'), inside.length, this._xrayLines(inside)) : ''}
      ${this._xraySection('issues', this.t('xray.issues'), this._xrayIssues(found).length, '')}
      ${this._xrayRemarks(found).length ? this._xraySection('compliance', this.t('tabs.compliance'), this._xrayRemarks(found).length, '', true) : ''}
      ${impact && !node.missing ? this._xraySection('breaks', this.t('xray.breaks'), impact.breaks.length, this._xrayLines(impact.breaks, '→')) : ''}
      ${impact?.goes_on.length ? this._xraySection('goes_on', this.t('xray.goes_on'), impact.goes_on.length, this._xrayLines(impact.goes_on, '→'), true) : ''}
      ${found.who_uses.length || found.reaches.length ? `
        <div class="xray-section">
          <button class="xray-open" data-xray-do="csv">${_icon('file-delimited-outline', 14)} ${this.t('graph.export_csv')}</button>
          <button class="xray-open" data-xray-do="md">${_icon('language-markdown-outline', 14)} ${this.t('graph.export_md')}</button>
        </div>` : ''}`;
  }

  // A long list starts folded; what was folded or not by hand stays so from one
  // object to the next.
  _xraySection(id, title, count, body, folded = false) {
    const head = `<h4>${title} <span class="xray-number">${count}</span></h4>`;
    if (!count) return `<div class="xray-section">${head}</div>`;
    const open = this._xrayFolds?.[id] ?? (!folded && count <= 15);
    return `
      <details class="xray-section" data-section="${id}" ${open ? 'open' : ''}>
        <summary>${_icon('chevron-right', 16)}${head}</summary>
        <div class="xray-section-body">${body}</div>
      </details>`;
  }

  // By type. `arrow` is the way the link goes, before what it goes through: a
  // room that is targeted, the entity of a device.
  _xrayLines(items, arrow = '') {
    const types = this._xrayTypes();
    const name = (one) => `<span class="xray-by">${arrow} ${_icon(types[one.type][0], 12)} ${this.escapeHtml(one.name)}</span>`;
    return Object.entries(types).map(([type, [icon, label]]) => {
      const own = items.filter(item => item.type === type);
      if (!own.length) return '';
      return `
        <h5>${_icon(icon, 14)} ${label} <span class="xray-number">${own.length}</span></h5>
        <ul class="xray-lines">${own.map(item => `
          <li><button class="xray-line" data-xray="${this.escapeHtml(item.id)}" title="${this.escapeHtml(item.id.includes(':') ? item.name : item.id)}">
            <span class="xray-line-name">${this.escapeHtml(item.name)}</span>
            ${item.via ? name(item.via) : ''}${item.through ? name(item.through) : ''}
            ${item.strength === 'template' ? `<span class="xray-tag">${this.t('xray.probable')}</span>` : ''}
            ${item.missing ? `<span class="xray-tag missing">${this.t('xray.missing')}</span>` : ''}
            ${this._xrayLineMarks(item)}
          </button></li>`).join('')}
        </ul>`;
    }).join('');
  }

  _xrayLineMarks(item) {
    if (!item.state) return item.disabled ? `<span class="xray-tag">${this.t('xray.disabled')}</span>` : '';
    const { words, marks } = this._xrayMarks(item.state, item.disabled);
    return marks && `<span class="xray-marks" role="img" title="${this.escapeHtml(words)}" aria-label="${this.escapeHtml(words)}">${marks}</span>`;
  }

  _xrayOpenButton(node) {
    if (node.missing || node.type === 'others') return '';
    const id = encodeURIComponent(node.id.slice(node.id.indexOf(':') + 1));
    const url = {
      device: `/config/devices/device/${id}`,
      area: `/config/areas/area/${id}`,
      floor: '/config/areas',
      label: '/config/labels',
      blueprint: '/config/blueprint/dashboard',
      dashboard: `/${id}`,
    }[node.type] || this.getHAEditUrl(node.id);
    const text = `${_icon('open-in-new', 14)} ${this.t('xray.open_ha')}`;
    return url
      ? `<a class="xray-open" href="${url}" target="_blank">${text}</a>`
      : `<button class="xray-open" data-xray-do="more-info">${text}</button>`;
  }

  // ── Its issues ──────────────────────────────────────────────────────

  // The remarks of the Compliance tab cost nothing, and the pills do not count
  // them: kept apart, the sheet gives the number its pill gave.
  _xrayIssues(found) {
    return this._notExcluded(found.issues).filter(issue => issue.issue_list !== 'compliance_issue_list');
  }

  _xrayRemarks(found) {
    return found.issues.filter(issue => issue.issue_list === 'compliance_issue_list');
  }

  // Built when the list is opened: a room can have hundreds.
  _fillXrayIssues(sheet, found) {
    const fill = {
      issues: (body) => this._renderCards(body, this._xrayIssues(found), { inXray: true }),
      compliance: (body) => this._renderXrayRemarks(body, this._xrayRemarks(found)),
    };
    for (const [id, draw] of Object.entries(fill)) {
      const section = sheet.querySelector(`details[data-section="${id}"]`);
      if (!section) continue;
      const body = section.querySelector('.xray-section-body');
      const open = () => {
        if (section.open && !body.childElementCount) draw(body);
      };
      open();
      section.addEventListener('toggle', open);
    }
  }

  _renderXrayRemarks(body, issues) {
    body.innerHTML = issues.map((issue, idx) => `
      <div class="ignored-row">
        <div class="ignored-info">
          <div class="ignored-name">${this.escapeHtml(issue.alias || issue.entity_id || '')}</div>
          <div class="ignored-what">${this.escapeHtml(this._issueTypeLabel(issue.type || ''))} — ${this.escapeHtml(this._issueMessage(issue))}</div>
        </div>
        ${issue.ignore_key ? `<div class="ignored-btns"><button data-idx="${idx}">${_icon('eye-off', 14)} ${this.t('ignore.button')}</button></div>` : ''}
      </div>`).join('');
    body.querySelectorAll('button').forEach(btn => {
      btn.addEventListener('click', () => this._openIgnoreDialog(issues[btn.dataset.idx], btn));
    });
  }

  // ── What it is linked to, as a file ─────────────────────────────────

  _exportXraySheet(format) {
    const { node, state, who_uses: usedBy, reaches: uses } = this._xraySheet?.found || {};
    if (!node) return;
    const slug = node.name.replace(/[^\p{L}\p{N}_-]+/gu, '_').slice(0, 40);
    if (format === 'csv') {
      const rows = (items, direction) => items.map(item => [
        item.id, item.name, item.type, item.kind, direction, item.strength, item.via?.name, item.through?.name,
      ]);
      this._downloadText(this._csvText([
        ['entity_id', 'label', 'type', 'relationship', 'direction', 'strength', 'via', 'through'],
        ...rows(usedBy, 'used_by'), ...rows(uses, 'uses'),
      ]), `haca-relations-${slug}.csv`, 'text/csv');
      return;
    }
    const types = this._xrayTypes();
    const lines = [`# ${this._mdText(node.name)}`, `\`${node.id}\` · ${this.t('xray.issues')}: ${state.issues}`, ''];
    for (const [title, items] of [[`← ${this.t('xray.used_by')}`, usedBy], [`→ ${this.t('xray.uses')}`, uses]]) {
      if (!items.length) continue;
      lines.push(`## ${title} (${items.length})`, '');
      for (const [type, [, label]] of Object.entries(types)) {
        const own = items.filter(item => item.type === type);
        if (!own.length) continue;
        lines.push(`**${label}**`, '', ...own.map(item => {
          const more = [item.via?.name, item.through?.name].filter(Boolean).map(name => this._mdText(name));
          if (item.strength === 'template') more.push(this.t('xray.probable'));
          return `- ${this._mdText(item.name)}  \`${item.id}\`${more.length ? ` — ${more.join(' · ')}` : ''}`;
        }), '');
      }
    }
    lines.push('---', `*HACA — ${this._fileDate()}*`, '');
    this._downloadText(lines.join('\n'), `haca-${slug}.md`, 'text/markdown');
  }

  // ── Clicks ──────────────────────────────────────────────────────────

  _onXraySheetClick(event) {
    const { key, trail } = this._xraySheet || {};
    if (!key) return;
    const target = event.target.closest('[data-xray], [data-xray-do], summary');
    if (!target) return;
    if (target.dataset.xray) {
      this._openXraySheet(target.dataset.xray, [...trail, key]);
    } else if (target.dataset.xrayDo === 'back') {
      this._openXraySheet(trail[trail.length - 1], trail.slice(0, -1));
    } else if (target.dataset.xrayDo === 'close') {
      this._closeXraySheet();
    } else if (target.dataset.xrayDo === 'more-info') {
      this._openMoreInfo(key);
    } else if (target.dataset.xrayDo === 'replace') {
      this._openReplace(key.slice('device:'.length), this._xraySheet.found.node.name);
    } else if (target.dataset.xrayDo) {
      this._exportXraySheet(target.dataset.xrayDo);
    } else if (target.parentElement.dataset.section) {
      const { dataset, open } = target.parentElement; // still as it was before the click
      this._xrayFolds = { ...this._xrayFolds, [dataset.section]: !open };
    }
  }
