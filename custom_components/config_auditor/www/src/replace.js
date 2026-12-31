  // ═══════════════════════════════════════════════════════════════════
  //  REPLACE A DEVICE — a window in four steps: which device, which entity
  //  for which, what will change, done. And what can still be undone, in the
  //  Backups tab. The server does the work: see device_replacement.py
  //  _openReplace · _loadReplacements
  // ═══════════════════════════════════════════════════════════════════

  // `flow` goes from step to step: the two devices, the rows of the table and
  // what was picked in each, then the preview, whose token is what is agreed to.
  _openReplace(id, name) {
    const flow = { old: id, name, find: '', newName: '' };
    // The window is out of the panel, and so of its styles.
    flow.card = this.createModal(`
      <style>
        .replace-head { padding: 18px 56px 14px 24px; border-bottom: 1px solid var(--divider-color); color: var(--primary-text-color); }
        .replace-head h2 { display: flex; align-items: center; gap: 8px; margin: 2px 0 0; font-size: 18px; outline: none; }
        .replace-body { flex: 1; min-height: 0; overflow-y: auto; padding: 4px 24px 18px; font-size: 14px; line-height: 1.5; color: var(--primary-text-color); }
        .replace-body ul { margin: 0; padding: 0; list-style: none; }
        .replace-body h3 { display: flex; align-items: center; gap: 8px; margin: 18px 0 6px; font-size: 14px; }
        .replace-body code { font-size: 12px; color: var(--secondary-text-color); }
        .replace-body li { padding: 3px 0; }
        .replace-body a { color: var(--primary-color); }
        .replace-find, .replace-body select { width: 100%; box-sizing: border-box; padding: 9px 12px; font: inherit; border: 1px solid var(--divider-color); border-radius: 8px; background: var(--card-background-color); color: var(--primary-text-color); }
        .replace-find { margin-bottom: 8px; }
        .haca-modal .replace-device { width: 100%; padding: 10px 12px; font: inherit; text-align: left; border: 1px solid var(--divider-color); border-radius: 10px; background: var(--card-background-color); color: var(--primary-text-color); overflow-wrap: anywhere; }
        .haca-modal .replace-device:hover { transform: none; filter: none; border-color: var(--primary-color); background: var(--secondary-background-color); color: var(--primary-text-color); }
        .replace-body :focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
        .replace-more { display: block; font-size: 12px; color: var(--secondary-text-color); }
        .replace-tag { display: inline-block; margin-left: 6px; padding: 0 8px; font-size: 11px; line-height: 18px; border: 1px solid var(--divider-color); border-radius: 9px; }
        .replace-tag.good { border-color: var(--success-color, #4caf50); }
        .replace-tag.warn { border-color: var(--warning-color, #ffa726); }
        .replace-body li.replace-row { display: grid; grid-template-columns: minmax(0, 1fr) 18px minmax(0, 1fr); gap: 10px; align-items: center; padding: 10px 0; border-bottom: 1px solid var(--divider-color); }
        .replace-row code { display: block; }
        .replace-body summary { cursor: pointer; }
        .replace-body pre { margin: 6px 0; padding: 10px; overflow-x: auto; font-size: 12px; border-radius: 8px; background: var(--secondary-background-color); color: var(--primary-text-color); }
        .replace-body pre .added { background: rgba(76, 175, 80, 0.25); }
        .replace-body pre .removed { background: rgba(239, 83, 80, 0.25); }
        .replace-body pre .place { color: var(--secondary-text-color); }
        .replace-alert { margin-top: 14px; padding: 4px 14px 10px; border: 1px solid var(--error-color, #ef5350); border-radius: 10px; }
        .replace-wait { padding: 40px 0; text-align: center; }
        .replace-wait svg { margin-bottom: 10px; animation: replace-spin 1s linear infinite; }
        @keyframes replace-spin { to { transform: rotate(360deg); } }
        .replace-foot { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 10px; padding: 14px 24px; border-top: 1px solid var(--divider-color); }
        .haca-modal .replace-foot button { padding: 9px 18px; font-size: 14px; font-weight: 600; border: 1px solid var(--divider-color); border-radius: 8px; background: var(--secondary-background-color); color: var(--primary-text-color); }
        .haca-modal .replace-foot button.main { border-color: transparent; background: var(--primary-color); color: white; }
        .haca-modal .replace-foot button:disabled { opacity: 0.5; cursor: not-allowed; }
        @media (max-width: 600px) {
          .replace-body li.replace-row { grid-template-columns: minmax(0, 1fr); gap: 6px; }
          .replace-row > svg { display: none !important; } /* over the style of the icon itself */
        }
      </style>
      <div class="replace-head">${this.t('replace.button')}<h2 tabindex="-1"></h2></div>
      <div class="replace-body"></div>
      <div class="replace-foot"></div>`);
    if (window.innerWidth > 600) flow.card.style.maxWidth = '760px';
    flow.card.setAttribute('role', 'dialog');
    flow.card.setAttribute('aria-modal', 'true');
    flow.card.setAttribute('aria-label', `${this.t('replace.button')}: ${name}`);
    flow.card.addEventListener('click', event => this._onReplaceClick(flow, event.target));
    flow.card.addEventListener('input', event => this._onReplaceInput(flow, event.target));
    return this._askReplaceDevices(flow);
  }

  _onReplaceClick(flow, target) {
    const button = target.closest('[data-device], [data-do]');
    if (!button) return undefined;
    if (button.dataset.device) return this._askReplacePairs(flow, button.dataset.device);
    return {
      devices: () => this._drawReplaceDevices(flow),
      pairs: () => this._drawReplacePairs(flow),
      preview: () => this._askReplacePreview(flow),
      apply: () => this._applyReplace(flow),
      done: () => this._drawReplaceDone(flow),
      undo: () => this._undoReplaceHere(flow),
      close: () => flow.card._closeModal(),
    }[button.dataset.do]();
  }

  _onReplaceInput(flow, target) {
    if (target.dataset.old) {
      this._pickReplace(flow, target.dataset.old, target.value);
      this._drawReplacePairs(flow, target.dataset.old);
    } else if (target.type === 'search') {
      flow.find = target.value;
      flow.card.querySelector('.replace-devices').innerHTML = this._replaceDevicesHtml(flow);
    }
  }

  // `buttons`: what each does, its label, and whether it is the main one or cannot be used yet.
  _drawReplace(flow, body, buttons = []) {
    const part = (name) => flow.card.querySelector(name);
    const title = part('h2');
    title.innerHTML = `${this.escapeHtml(flow.name)}${flow.newName ? ` ${_icon('chevron-right', 18)} ${this.escapeHtml(flow.newName)}` : ''}`;
    part('.replace-body').innerHTML = body;
    part('.replace-body').scrollTop = 0;
    part('.replace-foot').innerHTML = buttons.map(([action, label, { main, off } = {}]) =>
      `<button type="button" data-do="${action}" class="${main ? 'main' : ''}"${off ? ' disabled' : ''}>${label}</button>`).join('');
    title.focus({ preventScroll: true }); // the button that was clicked is gone
  }

  // What the server answers, or null once its refusal is on the screen. `back`
  // is the step to return to.
  async _askReplace(flow, message, back, waiting = this.t('misc.loading')) {
    this._drawReplace(flow, `<div class="replace-wait" role="status">${_icon('loading', 28)}<br>${waiting}</div>`);
    const answer = await this._hass.callWS(message)
      .catch(error => ({ success: false, error: error?.message || this.t('misc.error_unknown') }));
    if (answer.success) return answer;
    if (!flow.card.isConnected && (message.dry_run === false || message.replacement_id)) {
      this._showToast(answer.error, 'error');
    }
    this._drawReplace(flow,
      `<div class="replace-alert" role="alert"><h3>${_icon('alert', 18)} ${this.t('notifications.error')}</h3>${this.escapeHtml(answer.error)}</div>`,
      [['close', this.t('actions.close')], ...(back ? [[back, this.t('pagination.prev')]] : [])]);
    return null;
  }

  // ── 1. Which device ─────────────────────────────────────────────────

  async _askReplaceDevices(flow) {
    const found = await this._askReplace(flow, { type: 'haca/replace_candidates', old_device: flow.old });
    if (!found) return;
    flow.devices = found.devices;
    this._drawReplaceDevices(flow);
  }

  _drawReplaceDevices(flow) {
    flow.newName = '';
    const find = this.t('replace.find');
    this._drawReplace(flow, `
      <p>${this.t('replace.choose')}</p>
      <input type="search" class="replace-find" value="${this.escapeHtml(flow.find)}" placeholder="${find}" aria-label="${find}">
      <ul class="replace-devices">${this._replaceDevicesHtml(flow)}</ul>`,
    [['close', this.t('actions.cancel')]]);
  }

  _replaceDevicesHtml({ devices, find }) {
    const words = find.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = devices.filter(one => {
      const text = [one.name, one.area, one.model].join(' ').toLowerCase();
      return words.every(word => text.includes(word));
    });
    if (!shown.length) return `<li>${this.t('xray.nothing')}</li>`;
    return shown.map(one => {
      const more = [one.area, one.model,
        one.added && this.t('replace.added', { date: new Date(one.added).toLocaleDateString(this._language) })];
      return `
        <li><button type="button" class="replace-device" data-device="${this.escapeHtml(one.id)}">
          <b>${this.escapeHtml(one.name)}</b>
          ${one.unavailable ? `<span class="replace-tag warn">${this.t('recorder.unavailable_badge')}</span>` : ''}
          ${one.used === false ? `<span class="replace-tag good">${this.t('replace.unused')}</span>` : ''}
          <span class="replace-more">${this.escapeHtml(more.filter(Boolean).join(' · '))}</span>
        </button></li>`;
    }).join('');
  }

  // ── 2. Which entity for which ───────────────────────────────────────

  async _askReplacePairs(flow, id) {
    flow.new = id;
    flow.newName = flow.devices.find(one => one.id === id).name;
    const shown = await this._askReplace(
      flow, { type: 'haca/replace_device', old_device: flow.old, new_device: id }, 'devices');
    if (!shown) return undefined;
    flow.news = [...shown.pairs.map(pair => pair.new), ...shown.unpaired_new];
    flow.rows = [
      ...shown.pairs.map(pair => ({
        ...pair.old, candidates: pair.candidates, pick: pair.new.entity_id,
        unsure: pair.confidence === 'likely' ? pair.new.entity_id : null,
      })),
      ...shown.unpaired_old.map(one => ({ ...one, pick: '' })),
    ];
    // A remote has none: its buttons are in the automations only.
    return flow.rows.length ? this._drawReplacePairs(flow) : this._askReplacePreview(flow);
  }

  // Each new entity serves once: taken from another row, that one gets what this one had.
  _pickReplace(flow, old, picked) {
    const row = flow.rows.find(one => one.entity_id === old);
    const other = picked && flow.rows.find(one => one !== row && one.pick === picked);
    if (other) other.pick = row.pick;
    row.pick = picked;
  }

  // `at` is the row just changed: the table is drawn again under the user's hand.
  _drawReplacePairs(flow, at = null) {
    const name = (one) => this.escapeHtml(one.name === one.entity_id ? one.name : `${one.name} (${one.entity_id})`);
    const picked = new Set(flow.rows.map(row => row.pick));
    const free = flow.news.filter(one => !picked.has(one.entity_id));
    const rows = flow.rows.map(row => {
      const domain = row.entity_id.split('.')[0] + '.';
      const place = ({ entity_id: id }) => (row.candidates.includes(id) ? row.candidates.indexOf(id) : row.candidates.length);
      const offered = flow.news.filter(one => one.entity_id.startsWith(domain)).sort((a, b) => place(a) - place(b));
      return `
        <li class="replace-row">
          <div><b>${this.escapeHtml(row.name)}</b><code>${this.escapeHtml(row.entity_id)}</code></div>
          ${_icon('chevron-right', 18)}
          <div>
            <select data-old="${this.escapeHtml(row.entity_id)}" aria-label="${this.escapeHtml(row.name)}">
              <option value="">${this.t('replace.no_match')}</option>
              ${offered.map(one => `<option value="${this.escapeHtml(one.entity_id)}"${one.entity_id === row.pick ? ' selected' : ''}>${name(one)}</option>`).join('')}
            </select>
            ${row.pick && row.pick === row.unsure ? `<span class="replace-tag warn">${this.t('replace.check')}</span>` : ''}
            ${row.pick ? '' : this._replaceUsers(row)}
          </div>
        </li>`;
    }).join('');
    const body = `
      <p>${this.t('replace.pairs')}</p>
      <ul>${rows}</ul>
      ${this._replaceBlock('plus', this.t('replace.new_only'), free.map(name))}`;
    if (at) {
      const place = flow.card.querySelector('.replace-body');
      const top = place.scrollTop;
      place.innerHTML = body;
      place.scrollTop = top;
      [...place.querySelectorAll('select')].find(one => one.dataset.old === at)?.focus({ preventScroll: true });
      return;
    }
    this._drawReplace(flow, body, [
      ['devices', this.t('pagination.prev')], ['preview', this.t('pagination.next'), { main: true }]]);
  }

  // What still uses an entity that nothing replaces.
  _replaceUsers({ used_by: users }) {
    if (!users?.length) return '';
    return `<span class="replace-more">${_icon('alert', 12)} ${this.t('xray.used_by')}: ${this.escapeHtml(users.map(one => one.name).join(', '))}</span>`;
  }

  // ── 3. What will change ─────────────────────────────────────────────

  // Every row is sent: what is previewed is the table as it is on the screen.
  _replaceMessage(flow) {
    return {
      type: 'haca/replace_device', old_device: flow.old, new_device: flow.new,
      pairs: Object.fromEntries(flow.rows.map(row => [row.entity_id, row.pick || null])),
    };
  }

  // `items` are HTML already.
  _replaceBlock(icon, title, items) {
    if (!items.length) return '';
    return `<h3>${_icon(icon, 16)} ${title}</h3><ul>${items.map(item => `<li>${item}</li>`).join('')}</ul>`;
  }

  async _askReplacePreview(flow) {
    const back = flow.rows.length ? 'pairs' : 'devices';
    const shown = await this._askReplace(flow, this._replaceMessage(flow), back);
    if (!shown) return;
    flow.shown = shown;
    const code = (id) => `<code>${this.escapeHtml(id)}</code>`;
    const arrow = _icon('chevron-right', 12);
    const written = (title, detail, diff) => `
      <details><summary>${this.escapeHtml(title)}${detail ? ` <span class="replace-more">${this.escapeHtml(detail)}</span>` : ''}</summary>
      <pre>${this._replaceDiff(diff)}</pre></details>`;
    const refused = this._replaceBlock('alert', this.t('replace.refused'),
      shown.refused.map(one => `<b>${this.escapeHtml(one.where)}</b>: ${this.escapeHtml(one.error)}`));
    const changes = [
      ...shown.pairs.map(pair => [
        [pair.old.entity_id, pair.old_becomes], [pair.new.entity_id, pair.old.entity_id],
      ].map(names => names.map(code).join(` ${arrow} `)).join('<br>')),
      ...shown.files.map(file => written(file.path, file.entries.map(entry => entry.name).join(', '), file.diff)),
      ...shown.stores.map(store => written(store.title, '', store.diff)),
      ...shown.helpers.map(helper => this.escapeHtml(helper.title)),
    ];
    this._drawReplace(flow, `
      ${refused && `<div class="replace-alert" role="alert">${refused}</div>`}
      <p>${this.t('replace.preview')}</p>
      ${this._replaceBlock('playlist-check', this.t('modals.changes_identified'), changes)}
      ${this._replaceBlock('pause-circle-outline', this.t('replace.paused'), shown.paused.map(one => this.escapeHtml(one.name)))}
      ${this._replaceLeft(shown)}`,
    [[back, this.t('pagination.prev')], ['apply', this.t('actions.apply'), { main: true, off: !shown.can_apply }]]);
  }

  // What stays as it is, and why: to be seen before, and again once it is done.
  _replaceLeft({ left, unpaired_old: alone }) {
    return this._replaceBlock('alert-circle-outline', this.t('modals.left_unchanged'), [
      ...alone.filter(one => one.used_by.length).map(one => `<b>${this.escapeHtml(one.name)}</b>${this._replaceUsers(one)}`),
      ...left.map(({ where, text }) => (text.includes(where) ? '' : `<b>${this.escapeHtml(where)}</b>: `) + this.escapeHtml(text)),
    ]);
  }

  _replaceDiff(diff) {
    const kinds = { '+': 'added', '-': 'removed', '@': 'place' };
    return diff.split('\n').slice(2) // the two lines that name the file
      .map(line => `<span class="${kinds[line[0]] || ''}">${this.escapeHtml(line)}</span>`).join('\n');
  }

  // ── 4. Done, and undone ─────────────────────────────────────────────

  // The window can be closed in the meantime: what was asked for goes on, and says so.
  _replaceIsDone(flow, message, draw) {
    this.scanAll(); // the house and the issues are those of before
    if (flow.card.isConnected) draw();
    else this._showToast(message, 'success');
  }

  async _applyReplace(flow) {
    const done = await this._askReplace(
      flow, { ...this._replaceMessage(flow), dry_run: false, token: flow.shown.token }, 'preview', this.t('fix.applying'));
    if (!done) return;
    flow.done = done;
    this._replaceIsDone(flow, done.message, () => this._drawReplaceDone(flow));
  }

  _drawReplaceDone(flow) {
    this._drawReplace(flow, `
      <h3 role="status">${_icon('check-circle-outline', 20)} ${this.escapeHtml(flow.done.message)}</h3>
      ${this._replaceLeft(flow.done)}
      <p>${this.t('replace.old_stays')}</p>
      <a href="/config/devices/device/${encodeURIComponent(flow.old)}" target="_blank">${_icon('open-in-new', 14)} ${this.t('xray.open_ha')}</a>`,
    [['undo', this.t('replace.undo')], ['close', this.t('actions.close'), { main: true }]]);
  }

  async _undoReplaceHere(flow) {
    if (!confirm(this.t('replace.undo_confirm', { old: flow.name, new: flow.newName }))) return;
    const undone = await this._askReplace(
      flow, { type: 'haca/undo_replace_device', replacement_id: flow.done.replacement_id }, 'done', this.t('fix.applying'));
    if (!undone) return;
    this._replaceIsDone(flow, undone.message, () => this._drawReplace(flow,
      `<h3 role="status">${_icon('check-circle-outline', 20)} ${this.escapeHtml(undone.message)}</h3>`,
      [['close', this.t('actions.close'), { main: true }]]));
  }

  // In the Backups tab, and only once a device was replaced.
  async _loadReplacements() {
    const place = this.shadowRoot.querySelector('#replacements-list');
    let found;
    try {
      ({ replacements: found } = await this._hass.callWS({ type: 'haca/replacements' }));
    } catch (error) {
      place.innerHTML = `<p>${this.escapeHtml(this.t('misc.error_loading', { error: error?.message || String(error) }))}</p>`;
      return;
    }
    place.innerHTML = found.length ? `
      <h3>${_icon('swap-horizontal', 18)} ${this.t('replace.list')}</h3>
      ${found.map((one, at) => `
        <div class="ignored-row">
          <div class="ignored-info">
            <div class="ignored-name">${this.escapeHtml(one.old)} ${_icon('chevron-right', 14)} ${this.escapeHtml(one.new)}</div>
            <div class="ignored-what">${new Date(one.date).toLocaleString(this._language)}</div>
          </div>
          <div class="ignored-btns"><button data-at="${at}">${_icon('backup-restore', 14)} ${this.t('replace.undo')}</button></div>
        </div>`).join('')}` : '';
    place.querySelectorAll('button').forEach(button => {
      button.addEventListener('click', () => this._undoReplacement(found[button.dataset.at], button));
    });
  }

  async _undoReplacement({ id, old, new: other }, button) {
    if (!confirm(this.t('replace.undo_confirm', { old, new: other }))) return;
    button.disabled = true;
    const undone = await this._hass.callWS({ type: 'haca/undo_replace_device', replacement_id: id })
      .catch(error => ({ success: false, error: error?.message || this.t('misc.error_unknown') }));
    this._showToast(undone.success ? undone.message : undone.error, undone.success ? 'success' : 'error');
    if (undone.success) this.scanAll();
    this._loadReplacements();
  }
