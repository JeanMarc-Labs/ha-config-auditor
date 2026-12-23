  // ═══════════════════════════════════════════════════════════════════
  //  THE SCORE — what each solved issue brings, "Where to start" under
  //  the tiles, the list by object, and how the score is calculated.
  // ═══════════════════════════════════════════════════════════════════

  // "+3.1 pts". One issue in a large house is worth a few hundredths of a
  // point: two decimals below 1, so that it does not read as nothing.
  _points(gain, sign = '+') {
    const format = (n) => n.toLocaleString(this._language, { maximumFractionDigits: n < 1 ? 2 : 1 });
    return this.t('score.points', { n: gain < 0.01 ? '< ' + format(0.01) : sign + format(gain) });
  }

  // Nothing for what costs nothing: a cosmetic issue, or a gain not recorded.
  _gainPill(gain, sign = '+') {
    if (!gain) return '';
    return `<span class="gain-pill" title="${this.t('score.gain_title')}">${this.escapeHtml(this._points(gain, sign))}</span>`;
  }

  // What an issue is about. The server groups the same way (object_of in
  // health_score.py): a line below announces the issues found with this.
  _objectOf(issue) {
    return issue.entity_id || issue.alias || issue.haca_id || '';
  }

  _objectName(object, issues) {
    return issues.find(i => i.alias)?.alias || object;
  }

  // Scores of two models do not compare. None before 1.9.0.
  _sameScoreModel(a, b) {
    return (a?.score_model || 0) === (b?.score_model || 0);
  }

  // ── "Where to start" ──────────────────────────────────────────────────

  _initScoreBlock() {
    this.shadowRoot.querySelector('#score-help')?.addEventListener('click', () => this._showScoreHelp());

    const block = this.shadowRoot.querySelector('#start-here');
    if (!block) return;
    // The browser may refuse its storage (private window): open, then.
    const KEY = 'haca_start_here';
    try { block.open = localStorage.getItem(KEY) !== 'closed'; } catch (_) { block.open = true; }
    block.addEventListener('toggle', () => {
      try { localStorage.setItem(KEY, block.open ? 'open' : 'closed'); } catch (_) { /* not remembered */ }
    });
  }

  _renderStartHere(lines) {
    const block = this.shadowRoot.querySelector('#start-here');
    if (!block) return;
    block.hidden = !lines.length;
    const list = block.querySelector('.start-list');
    list.innerHTML = lines.map((line, idx) => `
      <button class="start-row" data-idx="${idx}">
        ${this._gainPill(line.score_gain)}
        <span class="start-what">
          <span class="start-name">${this.escapeHtml(line.alias || line.object)}</span>
          <span class="start-types">${this.escapeHtml(line.types.map(type => this._issueTypeLabel(type || '')).join(' · '))}</span>
        </span>
        <span class="start-count">${this.t('history.issues_total', { total: Number(line.issue_count) })}</span>
        ${_icon('chevron-right', 18)}
      </button>`).join('');
    list.querySelectorAll('.start-row').forEach(row => {
      row.addEventListener('click', () => this._showObject(lines[row.dataset.idx].object));
    });
  }

  // ── The issues of one object, in Issues › All ─────────────────────────

  // null shows everything again.
  _showObject(object) {
    this._shownObject = object;
    this._pagSet('issues-all', { page: 0 }, () => {});
    this._restoreFilterChip('issues-all', 'all');
    this.renderIssues(this.shadowRoot.querySelector('#issues-all')?._allIssues || [], 'issues-all');
    if (object === null) return;
    this.switchTab('issues');
    this.switchSubtab('all');
    const banner = this.shadowRoot.querySelector('.object-banner');
    banner?.querySelector('button').focus({ preventScroll: true });
    // The line clicked is above the list. After the scroll switchTab() asks for
    // in the same way, which stops at the top of the tab.
    requestAnimationFrame(() => banner?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  // Above the list, so that a short one is not taken for the whole.
  _objectBanner(issues) {
    return `
      <div class="object-banner">
        <span class="object-name">${this.escapeHtml(this._objectName(this._shownObject, issues))}</span>
        <span>${this.t('history.issues_total', { total: issues.length })}</span>
        <button>${_icon('close', 14)} ${this.t('score.show_all')}</button>
      </div>`;
  }

  // ── Issues › All, by category or by object ────────────────────────────

  _issueView() {
    // The browser may refuse its storage (private window): not remembered, then.
    if (!this._view) {
      try { this._view = localStorage.getItem('haca_issue_view'); } catch (_) { /* by category */ }
    }
    return this._view === 'object' ? 'object' : 'category';
  }

  _initIssueView() {
    const buttons = [...this.shadowRoot.querySelectorAll('#issue-view .segment-btn')];
    const mark = () => buttons.forEach(btn => {
      const on = btn.dataset.view === this._issueView();
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', on);
    });
    mark();
    buttons.forEach(btn => btn.addEventListener('click', () => {
      this._view = btn.dataset.view;
      try { localStorage.setItem('haca_issue_view', this._view); } catch (_) { /* not remembered */ }
      mark();
      // Also the way out of the issues of one object: both views show them all.
      this._shownObject = null;
      this._pagSet('issues-all', { page: 0 }, () => {});
      this._redrawAllIssues();
    }));
  }

  _redrawAllIssues() {
    const container = this.shadowRoot.querySelector('#issues-all');
    if (container) this.renderIssues(container._allIssues || [], 'issues-all', container._lastFilter);
  }

  // [object, its issues], in the order of the server's gains: those of
  // "Where to start" first. What brings nothing comes last, as listed.
  _objectsOf(issues) {
    const objects = new Map((this._lastData?.object_gains || []).map(([object]) => [object, []]));
    for (const issue of issues) {
      const object = this._objectOf(issue);
      if (!objects.has(object)) objects.set(object, []);
      objects.get(object).push(issue);
    }
    return [...objects].filter(([, own]) => own.length);
  }

  // `issues` is the whole list, `objects` what the filter and the page leave of
  // it. The gain is that of the whole object, hence "1 / 3" under a filter.
  _renderObjects(container, objects, issues) {
    const gains = new Map(this._lastData?.object_gains || []);
    const totals = new Map(this._objectsOf(issues).map(([object, own]) => [object, own.length]));
    if (!this._openObjects) this._openObjects = new Set();

    container.innerHTML = objects.map(([object, own], idx) => {
      own.sort((a, b) => (b.score_gain || 0) - (a.score_gain || 0));
      const worst = ['high', 'medium'].find(severity => own.some(i => i.severity === severity)) || 'low';
      const name = this._objectName(object, own);
      const types = [...new Set(own.map(i => this._issueTypeLabel(i.type || '')))];
      const total = totals.get(object);
      return `
        <details class="object-item ${worst}" data-idx="${idx}">
          <summary class="start-row">
            <span class="object-gain">${this._gainPill(gains.get(object))}</span>
            <span class="start-what">
              <span class="start-name">${this.escapeHtml(name)}</span>
              ${name === object ? '' : `<span class="object-id">${this.escapeHtml(object)}</span>`}
              <span class="start-types">${this.escapeHtml(types.join(' · '))}</span>
            </span>
            <span class="start-count">${this.t('history.issues_total', { total: own.length < total ? `${own.length} / ${total}` : total })}</span>
            ${_icon('chevron-right', 18)}
          </summary>
          <div class="object-issues"></div>
        </details>`;
    }).join('');

    // The cards are built when a line is opened, which it stays when the list
    // is drawn again.
    container.querySelectorAll('.object-item').forEach(line => {
      const [object, own] = objects[line.dataset.idx];
      const body = line.querySelector('.object-issues');
      const fill = () => {
        if (!body.childElementCount) this._renderCards(body, own);
      };
      line.open = this._openObjects.has(object);
      if (line.open) fill();
      line.addEventListener('toggle', () => {
        this._openObjects[line.open ? 'add' : 'delete'](object);
        if (line.open) fill();
      });
    });
  }

  // ── How the score is calculated ───────────────────────────────────────

  _showScoreHelp() {
    const card = this.createModal(`
      <div style="padding:24px;overflow-y:auto;font-size:14px;line-height:1.6;color:var(--primary-text-color);">
        <h2 style="margin:0 0 12px;padding-right:36px;font-size:18px;">${this.t('score.help_title')}</h2>
        ${['score.help_cost', 'score.help_critical', 'score.help_free'].map(key => `<p style="margin:0 0 12px;">${this.t(key)}</p>`).join('')}
      </div>`);
    if (window.innerWidth > 600) card.style.maxWidth = '520px';
  }
