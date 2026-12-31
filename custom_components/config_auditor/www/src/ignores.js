  // ═══════════════════════════════════════════════════════════════════
  //  IGNORING — the dialog behind every "Ignore" button, the ignored
  //  issues folded under each list, and the "What HACA ignores" page.
  // ═══════════════════════════════════════════════════════════════════

  // ── Small helpers ─────────────────────────────────────────────────────

  // A compliance issue carries a key and its parameters, not a final text.
  _issueMessage(issue) {
    return issue.message_key ? complianceMessage(issue, this.t.bind(this)) : (issue.message || '');
  }

  _issueTypeLabel(type) {
    const key = 'issue_types.types.' + type;
    const label = this.t(key);
    return label === key ? type : label;
  }

  // A day in Home Assistant's time zone, which is the one the end date is
  // read in, as YYYY-MM-DD: what Swedish writes, and what a date input takes.
  _haDay(instant, locale = 'sv-SE') {
    return new Date(instant).toLocaleDateString(locale, { timeZone: this.hass?.config?.time_zone });
  }

  _dayFromNow(days) {
    return this._haDay(Date.now() + days * 86400000);
  }

  // "Until the 15th" is stored as the midnight that ends the 15th.
  _lastIgnoredDay(until, locale) {
    return this._haDay(Date.parse(until) - 1, locale);
  }

  // ── The dialog ────────────────────────────────────────────────────────

  // On some issues the entity itself can be ignored, by adding its entity_id
  // to a pattern list: one a label cannot reach (missing, or its device is
  // off), or one that is only too talkative. The key names are spelled out:
  // scripts/check_translation_keys.py cannot see one assembled at runtime.
  _entityIgnoreOf(issue) {
    if (!issue.entity_id) return null;
    if (issue.type === 'noisy_entity') {
      return {
        option:  'noisy_scan_exclude_patterns',
        label:   this.t('actions.noisy_ignore'),
        hint:    this.t('actions.noisy_ignore_title'),
        already: 'actions.noisy_ignore_already',
        success: 'actions.noisy_ignore_success',
        error:   'actions.noisy_ignore_error',
      };
    }
    if (['dashboard_missing_entity', 'unavailable_entity', 'zombie_entity'].includes(issue.type)) {
      return {
        option:  'haca_ignore_patterns',
        label:   this.t('actions.entity_ignore'),
        hint:    this.t('actions.entity_ignore_title'),
        already: 'actions.entity_ignore_already',
        success: 'actions.entity_ignore_success',
        error:   'actions.entity_ignore_error',
      };
    }
    return null;
  }

  // `trigger` is the button clicked, on an issue's card. On an issue already
  // ignored the dialog changes its reason and its date, and nothing else.
  _openIgnoreDialog(issue, trigger = null) {
    const editing = !!issue.ignored_at;
    const entity = editing ? null : this._entityIgnoreOf(issue);
    const lastDay = issue.ignore_until ? this._lastIgnoredDay(issue.ignore_until) : '';
    const field = 'width:100%;box-sizing:border-box;margin-top:6px;padding:9px 12px;border:1px solid var(--divider-color);'
      + 'border-radius:8px;background:var(--card-background-color);color:var(--primary-text-color);font:inherit;font-size:14px;';
    const button = 'padding:9px 18px;border-radius:8px;font-size:14px;font-weight:600;';
    const choice = (value, label, hint, checked) => `
      <label style="display:flex;gap:10px;align-items:flex-start;cursor:pointer;">
        <input type="radio" name="scope" value="${value}"${checked ? ' checked' : ''} style="margin-top:3px;">
        <span><b>${label}</b>${hint ? `<br><span style="font-size:12px;color:var(--secondary-text-color);">${hint}</span>` : ''}</span>
      </label>`;

    const card = this.createModal(`
      <form style="padding:24px;overflow-y:auto;display:flex;flex-direction:column;gap:18px;font-size:14px;color:var(--primary-text-color);">
        <div style="padding-right:36px;">
          <h2 style="margin:0 0 6px;font-size:18px;">${this.t('ignore.button')}</h2>
          <div style="font-weight:600;word-break:break-word;">${this.escapeHtml(issue.alias || issue.entity_id || '')}</div>
          <div style="font-size:13px;color:var(--secondary-text-color);word-break:break-word;">${this.escapeHtml(this._issueMessage(issue))}</div>
        </div>
        ${entity ? `
        <div role="radiogroup" style="display:flex;flex-direction:column;gap:10px;">
          ${choice('issue', this.t('ignore.scope_issue'), '', true)}
          ${choice('entity', entity.label, entity.hint, false)}
        </div>` : ''}
        <div data-part="details" style="display:flex;flex-direction:column;gap:14px;">
          <label>${this.t('ignore.duration')}
            <select name="duration" style="${field}">
              <option value="forever">${this.t('ignore.forever')}</option>
              <option value="7">${this.t('ignore.days', { n: 7 })}</option>
              <option value="30">${this.t('ignore.days', { n: 30 })}</option>
              <option value="date"${lastDay ? ' selected' : ''}>${this.t('ignore.until_date')}</option>
            </select>
            <input type="date" name="until" min="${this._dayFromNow(0)}" value="${lastDay}" aria-label="${this.t('ignore.until_date')}" style="${field}">
          </label>
          <label>${this.t('ignore.reason')}
            <textarea name="reason" rows="2" maxlength="500" style="${field}resize:vertical;">${this.escapeHtml(issue.ignore_reason || '')}</textarea>
          </label>
        </div>
        <div style="display:flex;flex-wrap:wrap;justify-content:flex-end;gap:10px;">
          <button type="button" data-part="cancel" style="${button}background:var(--secondary-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);">${this.t('actions.cancel')}</button>
          <button type="submit" style="${button}background:var(--primary-color);color:white;border:none;">${this.t('ignore.button')}</button>
        </div>
      </form>
    `);
    if (window.innerWidth > 600) card.style.maxWidth = '520px';

    const form = card.querySelector('form');
    const { duration, until, reason } = form.elements;
    const wholeEntity = () => form.elements.scope?.value === 'entity';
    const refresh = () => {
      // A pattern has neither a reason nor an end date.
      form.querySelector('[data-part="details"]').style.display = wholeEntity() ? 'none' : 'flex';
      const dated = duration.value === 'date' && !wholeEntity();
      until.style.display = dated ? 'block' : 'none';
      until.required = dated;
      until.disabled = !dated;
    };
    form.addEventListener('change', refresh);
    refresh();

    form.querySelector('[data-part="cancel"]').addEventListener('click', () => card._closeModal());
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const submit = form.querySelector('[type="submit"]');
      submit.disabled = true;
      try {
        if (wholeEntity()) {
          await this._ignoreEntity(issue.entity_id, entity);
          this._markIssueExcluded(trigger);
          card._closeModal();
          return;
        }
        const days = Number(duration.value);
        await this.hass.callWS({
          type: 'haca/ignore_issue',
          ignore_key: issue.ignore_key,
          reason: reason.value,
          until: duration.value === 'date' ? until.value : (days ? this._dayFromNow(days) : null),
        });
        card._closeModal();
        this._showToast(this.t('ignore.done'), 'success');
        await this._afterIgnoreChange();
      } catch (err) {
        this._showIgnoreError(err);
      } finally {
        submit.disabled = false;
      }
    });
  }

  // Add the entity_id to a pattern list of the options, unless a pattern of
  // the list already covers it. It takes effect at the next scan.
  async _ignoreEntity(entityId, { option, already, success, error }) {
    const opts = await this.hass.callWS({ type: 'haca/get_options' });
    const list = Array.isArray(opts?.options?.[option]) ? opts.options[option].slice() : [];
    const pattern = list.find(p => {
      try { return window._hacaGlobToRegex(p).test(entityId); } catch (_) { return false; }
    });
    if (pattern) {
      this._showToast(this.t(already, { entity: entityId, pattern }), 'info');
      return;
    }
    const saved = await this.hass.callWS({ type: 'haca/save_options', options: { [option]: [...list, entityId] } });
    if (!saved?.success) throw new Error(this.t(error));
    this._showToast(this.t(success, { entity: entityId }), 'success');
  }

  async _unignoreIssue(key) {
    try {
      await this.hass.callWS({ type: 'haca/unignore_issue', ignore_key: key });
      await this._afterIgnoreChange();
    } catch (err) {
      this._showIgnoreError(err);
    }
  }

  _showIgnoreError(err) {
    this._showToast(this.t('notifications.error') + ': ' + (err?.message || err?.code || err), 'error');
  }

  // The server moved the issue, the counts and the score without a scan, so
  // no haca_scan_complete tells the panel: it reads them again itself.
  async _afterIgnoreChange() {
    // An answer already on its way may have left before the click, and
    // loadData() does nothing while it waits for one.
    while (this._dataLoading) await new Promise(done => setTimeout(done, 100));
    await this.loadData();
    if (this._activeTab === 'compliance') {
      // From the answer just read: no loader, so the page keeps its place.
      this._complianceAll = this._lastData?.compliance_issue_list || null;
      const el = this.shadowRoot.querySelector('#tab-compliance');
      if (el) this._renderCompliancePage(el, 'compliance-list');
    }
  }

  // ── Ignored issues ────────────────────────────────────────────────────

  // Those of one list on screen, by the id of its container. "All" leaves out
  // compliance, as it does for the issues themselves.
  _ignoredIn(containerId) {
    const list = {
      'issues-automations': 'automation_issue_list',
      'issues-scripts':     'script_issue_list',
      'issues-scenes':      'scene_issue_list',
      'issues-entities':    'entity_issue_list',
      'issues-helpers':     'helper_issue_list',
      'issues-performance': 'performance_issue_list',
      'issues-security':    'security_issue_list',
      'issues-blueprints':  'blueprint_issue_list',
      'issues-dashboards':  'dashboard_issue_list',
      'compliance-list':    'compliance_issue_list',
    }[containerId];
    return (this._lastData?.ignored_issues || []).filter(i => (list
      ? i.issue_list === list
      : i.issue_list !== 'compliance_issue_list' && (!this._shownObject || this._objectOf(i) === this._shownObject)
    ));
  }

  // Folded at the bottom of the list. The rows are built when it is opened:
  // every list is drawn again at each scan, most of them out of sight.
  _renderIgnoredFooter(container, containerId) {
    const ignored = this._ignoredIn(containerId);
    if (!ignored.length) return;
    if (!this._openIgnored) this._openIgnored = new Set();
    const footer = document.createElement('details');
    footer.className = 'ignored-block';
    footer.innerHTML = `
      <summary>${_icon('eye-off', 16)} ${this.t('ignore.list_title')} (${ignored.length})</summary>
      <div class="ignored-body"></div>`;
    const body = footer.querySelector('.ignored-body');
    const fill = () => {
      if (!body.childElementCount) this._fillIgnoredRows(body, ignored);
    };
    if (this._openIgnored.has(containerId)) {
      footer.open = true;
      fill();
    }
    footer.addEventListener('toggle', () => {
      this._openIgnored[footer.open ? 'add' : 'delete'](containerId);
      if (footer.open) fill();
    });
    container.appendChild(footer);
  }

  _fillIgnoredRows(body, issues) {
    body.innerHTML = issues.map((issue, idx) => {
      const type = this._issueTypeLabel(issue.type || '');
      const message = this._issueMessage(issue) || issue.location || '';
      // No longer found by the scans: there is nothing left to change, only
      // a choice to forget.
      const gone = issue.reported === false;
      const why = [
        issue.ignore_reason,
        issue.ignore_until && this.t('ignore.until', { date: this._lastIgnoredDay(issue.ignore_until, this._language) }),
        gone && this.t('ignore.not_reported'),
      ].filter(Boolean).join(' · ');
      return `
        <div class="ignored-row">
          <div class="ignored-info">
            <div class="ignored-name">${this.escapeHtml(issue.alias || issue.entity_id || type)}</div>
            <div class="ignored-what">${this.escapeHtml(message ? type + ' — ' + message : type)}</div>
            ${why ? `<div class="ignored-why">${this.escapeHtml(why)}</div>` : ''}
          </div>
          <div class="ignored-btns">
            ${gone ? '' : `<button class="ignored-edit" data-idx="${idx}">${_icon('pencil', 14)} ${this.t('actions.edit_ha')}</button>`}
            <button class="ignored-back" data-idx="${idx}">${_icon('eye', 14)} ${this.t('ignore.unignore')}</button>
          </div>
        </div>`;
    }).join('');
    body.querySelectorAll('.ignored-edit').forEach(btn => {
      btn.addEventListener('click', () => this._openIgnoreDialog(issues[btn.dataset.idx]));
    });
    body.querySelectorAll('.ignored-back').forEach(btn => {
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        await this._unignoreIssue(issues[btn.dataset.idx].ignore_key);
        btn.disabled = false;
      });
    });
  }

  // ── "What HACA ignores", at the top of the Configuration tab ──────────

  // Draws itself again without touching the form around it, which may hold
  // changes not saved yet. It shows what is saved.
  async _loadIgnoredPage() {
    const page = this.shadowRoot.querySelector('#ignored-page');
    if (!page) return;
    const failed = new Set();
    const read = (type) => this.hass.callWS({ type }).catch(err => {
      _hlog('WRN', type + ' failed: ' + (err?.message || err?.code));
      failed.add(type);
      return {};
    });
    const [listed, sources, saved] = await Promise.all([
      read('haca/list_ignored'), read('haca/list_ignore_sources'), read('haca/get_options'),
    ]);
    for (const source of sources.failed || []) failed.add(source);
    if (failed.has('haca/list_ignore_sources')) ['labels', 'floors', 'off_automations'].forEach(s => failed.add(s));

    const esc = (text) => this.escapeHtml(text);
    const options = saved.options || {};
    // The same record, under the names haca/get_data gives it.
    const issues = (listed.ignored || []).map(
      i => ({ ...i, ignore_reason: i.reason, ignore_until: i.until })
    );
    const chip = (html, jump) => jump
      ? `<button class="ignored-chip" data-jump="${esc(jump)}">${html}</button>`
      : `<span class="ignored-chip">${html}</span>`;
    const chips = (items) => `<div class="ignored-chips">${items.join('')}</div>`;
    const patterns = (list) => chips((list || []).map(p => chip(`<code>${esc(p)}</code>`)));

    const sourceRow = (source) => {
      const checks = source.checks.map(
        c => (c === '*' ? this.t('ignore.all_checks') : this._issueTypeLabel(c))
      ).join(', ');
      const count = `${this.t('tabs.entities')}: ${Number(source.entity_count)}`;
      const what = {
        entity: esc(source.id),
        area: `${this.t('ignore.area')} · ${count}`,
      }[source.kind] || count;
      const url = {
        device: '/config/devices/device/' + encodeURIComponent(source.id),
        area: '/config/areas/area/' + encodeURIComponent(source.id),
        floor: '/config/areas',
      }[source.kind];
      return `
        <div class="ignored-row">
          <div class="ignored-info">
            <div class="ignored-name">${esc(source.name)}</div>
            <div class="ignored-what">${what}</div>
            <div class="ignored-why">${esc(checks)}</div>
          </div>
          <div class="ignored-btns">
            ${url
              ? `<a href="${url}" target="_blank"><button>${_icon('open-in-new', 14)} ${this.t('actions.view')}</button></a>`
              : `<button data-more-info="${esc(source.id)}">${_icon('open-in-new', 14)} ${this.t('actions.view')}</button>`}
          </div>
        </div>`;
    };

    const types = options.excluded_issue_types || [];
    const labels = sources.labels || [];
    const floors = sources.floors || [];
    const off = sources.off_automations || [];
    const blocks = [
      { id: 'issues', source: 'haca/list_ignored', title: this.t('ignore.list_title'), count: issues.length, html: '' },
      {
        id: 'types', source: 'haca/get_options', title: this.t('ignore.types_off'), count: types.length,
        html: chips(types.map(type => chip(esc(this._issueTypeLabel(type)), `.cfg-type-row[data-type="${type}"]`))),
        jump: '.cfg-categories-root',
      },
      {
        id: 'labels', source: 'labels', title: this.t('config.haca_ignore_title'), count: labels.length,
        html: labels.map(sourceRow).join(''), jump: '#cfg-ignore-label',
      },
      {
        id: 'floors', source: 'floors', title: this.t('config.ignore_floors_title'), count: floors.length,
        html: floors.map(sourceRow).join(''), jump: '#cfg-ignore-floors',
      },
      {
        id: 'patterns', source: 'haca/get_options', title: this.t('config.ignore_patterns_title'),
        count: (options.haca_ignore_patterns || []).length,
        html: patterns(options.haca_ignore_patterns), jump: '#cfg-ignore-patterns',
      },
      {
        id: 'noisy', source: 'haca/get_options', title: this.t('config.noisy_exclude_title'),
        count: (options.noisy_scan_exclude_patterns || []).length,
        html: patterns(options.noisy_scan_exclude_patterns), jump: '#cfg-noisy-exclude-patterns',
      },
      {
        id: 'off', source: 'off_automations', title: this.t('config.ignore_off_automations'), count: off.length,
        html: chips(off.map(a => chip(`<span title="${esc(a.entity_id)}">${esc(a.name)}</span>`))),
        jump: '#cfg-ignore-off-automations',
      },
    ];

    const open = new Set([...page.querySelectorAll('details[open]')].map(d => d.dataset.block));
    page.innerHTML = `
      <div class="cfg-section-title">${_icon('eye-off', 18)}${this.t('ignore.page_title')}</div>
      <div class="cfg-section-hint">${this.t('ignore.page_hint')}</div>
      ${blocks.map(b => `
        <details class="ignored-block" data-block="${b.id}"${open.has(b.id) ? ' open' : ''}>
          <summary>${b.title} (${failed.has(b.source) ? '?' : b.count})</summary>
          <div class="ignored-body">
            <div data-rows="${b.id}">${failed.has(b.source)
              ? `<div class="ignored-empty">${this.t('misc.error_unknown')}</div>`
              : (b.count ? b.html : `<div class="ignored-empty">${this.t('misc.no_data')}</div>`)}</div>
            ${b.jump ? `<div class="ignored-btns"><button data-jump="${b.jump}">${_icon('pencil', 14)} ${this.t('actions.edit_ha')}</button></div>` : ''}
          </div>
        </details>`).join('')}`;

    if (issues.length) this._fillIgnoredRows(page.querySelector('[data-rows="issues"]'), issues);
    page.querySelectorAll('[data-more-info]').forEach(btn => {
      btn.addEventListener('click', () => this._openMoreInfo(btn.dataset.moreInfo));
    });
    page.querySelectorAll('[data-jump]').forEach(btn => {
      btn.addEventListener('click', () => {
        const target = this.shadowRoot.querySelector('#tab-config').querySelector(btn.dataset.jump);
        const row = target?.closest('.cfg-row') || target;
        // A list taller than the screen is shown from its top.
        row?.scrollIntoView({ behavior: 'smooth', block: row.offsetHeight > window.innerHeight ? 'start' : 'center' });
        target?.focus?.({ preventScroll: true });
      });
    });
  }
