  // ═══════════════════════════════════════════════════════════════════════
  //  THE MAP — what names what, as an animated graph. A click opens the
  //  sheet of an object beside it (xray_sheet.js)
  //  loadGraph · _graphShown · _drawD3Graph · _markGraphNode · exports
  // ═══════════════════════════════════════════════════════════════════════

  _graphNodeColor(node) {
    if (node.issues) {
      return node.severity === 'high' ? '#ef5350' :
             node.severity === 'medium' ? '#ffa726' : '#ffd54f';
    }
    return {
      automation: '#7b68ee',
      script:     '#20b2aa',
      scene:      '#ffa500',
      entity:     '#6dbf6d',
      blueprint:  '#e8a838',
      device:     '#a0a0b0',
    }[node.type] || '#888';
  }

  _graphNodeRadius(node) {
    const base = { automation: 10, script: 9, scene: 9, blueprint: 10, device: 8, entity: 6 };
    return (base[node.type] || 6) + Math.min(node.degree * 1.2, 12);
  }

  // The parts of D3 the map needs come with H.A.C.A, so it works without the
  // Internet. Read at the first opening of the tab only.
  async _loadD3() {
    if (window.d3?.forceSimulation) return window.d3;
    this._d3Loading ??= new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = '/config_auditor_static/haca-d3.cc92601e.js';
      s.onload = () => resolve(window.d3);
      s.onerror = () => reject(new Error(s.src));
      document.head.appendChild(s);
    });
    try {
      return await this._d3Loading;
    } catch (e) {
      this._d3Loading = null; // asked for again at the next opening
      throw e;
    }
  }

  // Asked for at each opening and after each scan. The graph on screen stays
  // until the answer comes, and after it when nothing has changed.
  async loadGraph() {
    const root = this.shadowRoot.querySelector('#graph-root');
    if (!root) return;
    const request = this._graphRequest = (this._graphRequest || 0) + 1;
    if (!this._graphDrawn) this._graphMessage(root, this.t('misc.loading'));
    try {
      const view = await this._hass.callWS({ type: 'haca/xray_graph' });
      const d3 = view.nodes?.length ? await this._loadD3() : null;
      // A newer answer is on its way, or the tab was left: it asks again when it opens.
      if (request !== this._graphRequest || this._activeTab !== 'carte') return;
      const failed = view.sources_failed || [];
      root.querySelector('#graph-partial').hidden = !failed.length;
      root.querySelector('#graph-partial-text').textContent = this.t('xray.partial', { sources: failed.join(', ') });
      if (!d3) {
        const excluded = view.ready && view.sources_excluded.length;
        this._graphMessage(root, excluded ? this.t('xray.excluded', {
          sources: view.sources_excluded.map(source => this.t('tabs.' + source)).join(', '),
        }) : this.t(view.ready ? 'xray.nothing' : 'misc.run_scan_graph'));
      } else {
        this._graphMessage(root, '');
        const drawn = JSON.stringify([view.nodes, view.links]);
        if (drawn !== this._graphDrawn) {
          this._graphView = this._graphPrepare(view);
          this._graphDrawn = drawn;
          this._drawD3Graph(d3);
        }
      }
      await this._loadXraySheet();
    } catch (e) {
      if (request !== this._graphRequest) return;
      this._graphMessage(root, this.t('misc.error_loading', { error: e?.message || String(e) }));
    }
  }

  // Said in the place of the graph, or '' to show it.
  _graphMessage(root, text) {
    root.querySelector('#graph-empty').style.display = text ? 'flex' : 'none';
    root.querySelector('#graph-empty-text').textContent = text;
    root.querySelector('#dep-graph-svg').style.display = text ? 'none' : 'block';
    if (text) {
      this._graphStopAll();
      this._graphDrawn = null;
    }
  }

  _graphPrepare({ nodes, links }) {
    const degree = new Map();
    for (const { source, target } of links) {
      for (const end of [source, target]) degree.set(end, (degree.get(end) || 0) + 1);
    }
    return {
      // A group is an entity among others here.
      nodes: nodes.map(node => ({
        ...node, type: node.type === 'group' ? 'entity' : node.type, degree: degree.get(node.id) || 0,
      })),
      links,
    };
  }

  // What the filters keep, with what it is linked to, or its lines would lead
  // nowhere.
  _graphShown() {
    const { nodes, links } = this._graphView;
    const type = this.shadowRoot.querySelector('#graph-type-filter')?.value || 'all';
    const kept = new Set(nodes
      .filter(node => (type === 'all' || node.type === type) && (!this._graphIssuesOnly || node.issues))
      .map(node => node.id));
    const shown = new Set(kept);
    for (const { source, target } of links) {
      if (kept.has(source)) shown.add(target);
      if (kept.has(target)) shown.add(source);
    }
    return {
      nodes: nodes.filter(node => shown.has(node.id)),
      links: links.filter(link => shown.has(link.source) && shown.has(link.target)),
    };
  }

  _drawD3Graph(d3) {
    const svg = this.shadowRoot.querySelector('#dep-graph-svg');
    if (!svg || !this._graphView) return;

    // Without a size yet, the simulation would only give NaN: at the next frame,
    // unless the tab was left.
    const W = svg.clientWidth  || svg.parentElement?.clientWidth  || 0;
    const H = svg.clientHeight || svg.parentElement?.clientHeight || 0;
    if (W < 10 || H < 10) {
      if (this._activeTab === 'carte') requestAnimationFrame(() => this._drawD3Graph(d3));
      else this._graphDrawn = null;
      return;
    }

    // What was there stays where it was: an issue ignored from the sheet, or a
    // filter put and taken off, must not throw the whole graph up in the air.
    const before = this._graphPlaces ??= new Map();
    for (const node of this._graphSimulation?.nodes() || []) before.set(node.id, node);

    // A simulation left running keeps asking for frames: a leak that ended in a
    // blank page after a few hours.
    this._graphSimulation?.stop();
    while (svg.firstChild) svg.removeChild(svg.firstChild);

    const svgSel = d3.select(svg);

    // Defs — arrowhead marker
    const defs = svgSel.append('defs');
    const mkArrow = (id, color) => defs.append('marker')
      .attr('id', id)
      .attr('viewBox', '0 -5 10 10').attr('refX', 22).attr('refY', 0)
      .attr('markerWidth', 6).attr('markerHeight', 6).attr('orient', 'auto')
      .append('path').attr('d', 'M0,-5L10,0L0,5').attr('fill', color);
    mkArrow('arrow-normal', 'var(--divider-color, #aaa)');
    mkArrow('arrow-issue', '#ef5350');
    mkArrow('arrow-blueprint', '#e8a838');

    // D3 writes in what it is given: copies.
    const shown = this._graphShown();
    const simNodes = shown.nodes.map(node => ({ ...node, x: before.get(node.id)?.x, y: before.get(node.id)?.y }));
    const simLinks = shown.links.map(link => ({ ...link }));
    const known = simNodes.filter(node => before.has(node.id)).length;
    const settled = known > 0 && known >= simNodes.length * 0.8;

    // Zoom behaviour. Once moved by hand, the view is left where it was put.
    const zoomG = svgSel.append('g').attr('class', 'zoom-root');
    const zoom = d3.zoom().scaleExtent([0.05, 4]).on('zoom', ev => {
      zoomG.attr('transform', ev.transform);
      if (ev.sourceEvent) this._graphMoved = true;
    });
    svgSel.call(zoom);
    this._d3Zoom   = zoom;
    this._d3SvgSel = svgSel;
    // D3 keeps the place of the view on the element, from one drawing to the next.
    zoomG.attr('transform', d3.zoomTransform(svg));

    // Force simulation
    const simulation = d3.forceSimulation(simNodes)
      .force('link',   d3.forceLink(simLinks).id(d => d.id).distance(d => {
        const types = d.source.type + '-' + d.target.type;
        if (types.includes('blueprint')) return 50;
        if (types.includes('device'))    return 40;
        if (types.includes('entity'))    return 30;
        return 45;
      }).strength(0.8))
      // Not from further away: groups without a link to each other would drift
      // apart until the names are too small to read.
      .force('charge', d3.forceManyBody().strength(d => -60 - d.degree * 5).distanceMax(150))
      .force('center', d3.forceCenter(W / 2, H / 2).strength(0.08))
      .force('collide', d3.forceCollide(d => this._graphNodeRadius(d) + 3))
      .alpha(settled ? 0.1 : 1)
      .alphaDecay(0.03);

    this._graphSimulation = simulation;

    // ── Edges ──────────────────────────────────────────────────────────
    const hasIssue = e => e.source.issues || e.target.issues;
    const edgeColor = e => e.kind === 'from_blueprint' ? '#e8a838' :
                            e.kind === 'calls'          ? '#20b2aa' :
                            hasIssue(e) ? '#ef535066' : 'var(--divider-color, #aaa)';
    const arrowId = e => e.kind === 'from_blueprint' ? 'arrow-blueprint' :
                          hasIssue(e) ? 'arrow-issue' : 'arrow-normal';

    const link = zoomG.append('g').attr('class', 'links')
      .selectAll('line').data(simLinks).join('line')
      .attr('stroke', edgeColor)
      .attr('stroke-width', e => e.kind === 'calls' ? 2 : 1)
      .attr('stroke-dasharray', e => e.kind === 'member_of' ? '4 3' : null)
      .attr('stroke-opacity', 0.6)
      .attr('marker-end', e => 'url(#' + arrowId(e) + ')');

    // ── Nodes ───────────────────────────────────────────────────────────
    const node = zoomG.append('g').attr('class', 'nodes')
      .selectAll('g').data(simNodes).join('g')
      .attr('class', 'node-g')
      .style('cursor', 'pointer')
      .call(d3.drag()
        // Not from the start: a click is one too, and would move them all.
        .on('drag', (ev, d) => {
          simulation.alphaTarget(0.3).restart();
          d.fx = ev.x; d.fy = ev.y;
        })
        .on('end', (ev, d) => {
          if (!ev.active) simulation.alphaTarget(0);
          d.fx = null; d.fy = null;
        })
      )
      .on('click', (ev, d) => {
        ev.stopPropagation();
        this._openXraySheet(d.id);
      });

    // Circle, its border in _markGraphNode()
    node.append('circle')
      .attr('class', 'node-dot')
      .attr('r', d => this._graphNodeRadius(d))
      .attr('fill', d => this._graphNodeColor(d))
      .attr('filter', d => d.issues ? 'drop-shadow(0 0 4px rgba(239,83,80,0.6))' : null);

    // Issue badge ring
    node.filter(d => d.severity === 'high')
      .append('circle')
      .attr('r', d => this._graphNodeRadius(d) + 4)
      .attr('fill', 'none')
      .attr('stroke', '#ef5350')
      .attr('stroke-width', 1.5)
      .attr('stroke-opacity', 0.5);

    // Label — only show for non-entity or high-degree nodes
    node.filter(d => d.type !== 'entity' || d.degree > 3 || d.issues)
      .append('text')
      .text(d => d.name.length > 22 ? d.name.slice(0, 20) + '…' : d.name)
      .attr('dy', d => -this._graphNodeRadius(d) - 4)
      .attr('text-anchor', 'middle')
      .attr('font-size', '10px')
      .attr('fill', 'var(--primary-text-color)')
      .attr('pointer-events', 'none');

    // Issue count badge
    node.filter(d => d.issues)
      .append('text')
      .text(d => d.issues)
      .attr('dy', '0.35em')
      .attr('text-anchor', 'middle')
      .attr('font-size', '9px')
      .attr('font-weight', '700')
      .attr('fill', 'white')
      .attr('pointer-events', 'none');

    // The whole name, for what has no label or a cut one
    node.append('title').text(d => d.name);

    // Click on the background → close the sheet
    svgSel.on('click', () => this._closeXraySheet());

    // Tick — a node without a position yet stays in the middle, rather than
    // filling the console with "Expected number, translate(NaN,NaN)"
    simulation.on('tick', () => {
      link.attr('x1', d => isNaN(d.source.x) ? 0 : d.source.x)
          .attr('y1', d => isNaN(d.source.y) ? 0 : d.source.y)
          .attr('x2', d => isNaN(d.target.x) ? 0 : d.target.x)
          .attr('y2', d => isNaN(d.target.y) ? 0 : d.target.y);
      node.attr('transform', d => {
        if (isNaN(d.x) || isNaN(d.y)) return `translate(${W/2},${H/2})`;
        return `translate(${d.x},${d.y})`;
      });
    });

    simulation.on('end', () => {
      if (!this._graphMoved && !this._xraySheet) this._graphResetZoom();
    });

    this._markGraphNode();
    this._graphSearch(this.shadowRoot.querySelector('#graph-search')?.value || '');
  }

  // The object whose sheet is open has a thick border. `bring` when it has just
  // been opened: from the sheet, one can go to an object that is out of view.
  _markGraphNode(bring = false) {
    if (!this._d3SvgSel) return;
    const key = this._xraySheet?.key;
    const plain = this._isDarkMode() ? 'rgba(255,255,255,0.25)' : 'rgba(0,0,0,0.15)';
    this._d3SvgSel.selectAll('.node-dot')
      .attr('stroke-width', d => d.id === key ? 4 : (d.issues ? 2.5 : 1))
      .attr('stroke', d => d.id === key ? 'var(--primary-color, #03a9f4)' : (d.issues ? '#b71c1c' : plain));

    const node = bring && this._graphSimulation?.nodes().find(d => d.id === key);
    if (!node || isNaN(node.x)) return;
    const svg = this._d3SvgSel.node();
    const width = svg.clientWidth;
    // On a narrow screen the sheet is over the lower half: the graph goes up to
    // the bar of the tabs, and the object in what is left.
    let height = svg.clientHeight;
    if (window.innerWidth < 1000) {
      svg.scrollIntoView({ behavior: 'smooth', block: 'start' });
      height = Math.max(120, Math.min(height, window.innerHeight * 0.45 - 84));
    }
    const [x, y] = window.d3.zoomTransform(svg).apply([node.x, node.y]);
    if (x > 40 && x < width - 40 && y > 40 && y < height - 40) return;
    this._d3SvgSel.transition().duration(400)
      .call(this._d3Zoom.translateTo, node.x, node.y, [width / 2, height / 2]);
  }

  // ── Stopping it all (disconnectedCallback) ──────────────────────────────
  _graphStopAll() {
    this._graphSimulation?.stop();
    this._graphSimulation = null;
    this._d3Zoom   = null;
    this._d3SvgSel = null;
    this._graphDrawn = null;
  }

  // All that is drawn, in view. The margin is for the names.
  _graphResetZoom() {
    const svg = this.shadowRoot.querySelector('#dep-graph-svg');
    const nodes = this._graphSimulation?.nodes() || [];
    if (!svg || !this._d3Zoom || !nodes.length || !window.d3) return;
    const W = svg.clientWidth  || 800;
    const H = svg.clientHeight || 600;
    const { x, y, scale } = this._graphFrame(nodes, W - 120, H - 80);
    this._graphMoved = false;
    this._d3SvgSel.transition().duration(500)
      .call(this._d3Zoom.transform, window.d3.zoomIdentity.translate(W / 2, H / 2).scale(scale).translate(-x, -y));
  }

  // The middle of the nodes, and the scale at which they fit: never larger than
  // drawn, nor smaller than one can zoom out.
  _graphFrame(nodes, width, height) {
    const span = (axis) => {
      const all = nodes.map(node => node[axis]);
      const [from, to] = [Math.min(...all), Math.max(...all)];
      return { middle: (from + to) / 2, size: Math.max(to - from, 1) };
    };
    const [x, y] = [span('x'), span('y')];
    return { x: x.middle, y: y.middle, scale: Math.max(0.05, Math.min(1, width / x.size, height / y.size)) };
  }

  _graphApplyFilters() {
    if (this._graphDrawn && window.d3) this._drawD3Graph(window.d3);
  }

  _graphSearch(query) {
    if (!this._d3SvgSel) return;
    const q = this._xrayPlain(query);
    const match = d => !q || this._xrayPlain(d.id).includes(q) || this._xrayPlain(d.name).includes(q);
    this._d3SvgSel.selectAll('.node-g circle').attr('opacity', d => match(d) ? 1 : 0.15);
    this._d3SvgSel.selectAll('.node-g text').attr('opacity', d => match(d) ? 1 : 0.1);
  }

  // ── Exports ───────────────────────────────────────────────────────────
  // All of the graph, whatever the filters.

  _graphExportCSV() {
    if (!this._graphDrawn) return;
    const nodes = new Map(this._graphView.nodes.map(node => [node.id, node]));
    const end = (id) => [id, nodes.get(id).name, nodes.get(id).type];
    this._downloadText(this._csvText([
      ['source_id', 'source_label', 'source_type', 'relationship', 'target_id', 'target_label', 'target_type'],
      ...this._graphView.links.map(({ source, target, kind }) => [...end(source), kind, ...end(target)]),
    ]), `haca-relations-${this._fileDate()}.csv`, 'text/csv');
  }

  _graphExportMD() {
    if (!this._graphDrawn) return;
    const { nodes, links } = this._graphView;
    const names = new Map(nodes.map(node => [node.id, node.name]));
    const usedBy = new Map();
    const uses = new Map();
    const add = (map, key, id) => map.set(key, [...(map.get(key) || []), id]);
    for (const { source, target } of links) {
      add(uses, source, target);
      add(usedBy, target, source);
    }
    const lines = [
      `# ${this.t('graph.title')}`,
      `${this._fileDate()} · ${nodes.length} ${this.t('graph.md_nodes')} · ${links.length} ${this.t('graph.md_edges')}`, '',
    ];
    const list = (title, ids) => {
      if (ids) lines.push(`**${title}**`, ...ids.map(id => `- ${this._mdText(names.get(id))}  \`${id}\``), '');
    };
    for (const [type, [, label]] of Object.entries(this._xrayTypes())) {
      const own = nodes.filter(node => node.type === type).sort((a, b) => a.name.localeCompare(b.name));
      if (!own.length) continue;
      lines.push('---', '', `## ${label} (${own.length})`, '');
      for (const node of own) {
        lines.push(`### ${this._mdText(node.name)}`);
        lines.push(`\`${node.id}\`${node.issues ? ` · ⚠️ ${this.t('xray.issues')}: ${node.issues}` : ''}`, '');
        list(`← ${this.t('xray.used_by')}`, usedBy.get(node.id));
        list(`→ ${this.t('xray.uses')}`, uses.get(node.id));
        if (!node.degree) lines.push(`*${this.t('graph.orphan')}*`, '');
      }
    }
    lines.push('---', '*HACA*', '');
    this._downloadText(lines.join('\n'), `haca-report-${this._fileDate()}.md`, 'text/markdown');
  }

  // The graph as it is on screen, with styles of its own: it is read alone.
  _graphSVGText() {
    const svg = this.shadowRoot.querySelector('#dep-graph-svg');
    if (!svg || !this._graphDrawn) return null;
    const W = svg.clientWidth  || 800;
    const H = svg.clientHeight || 600;
    const clone = svg.cloneNode(true);
    clone.setAttribute('width',  W);
    clone.setAttribute('height', H);
    clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    const style = document.createElementNS('http://www.w3.org/2000/svg', 'style');
    style.textContent = [
      'text { font-family: sans-serif; font-size: 10px; fill: #333; }',
      'line { stroke-opacity: 0.6; }',
      'circle { stroke-width: 1; }',
    ].join(' ');
    clone.insertBefore(style, clone.firstChild);
    return { text: new XMLSerializer().serializeToString(clone), W, H };
  }

  _graphExportSVG() {
    const svg = this._graphSVGText();
    if (svg) this._downloadText(svg.text, `haca-graph-${this._fileDate()}.svg`, 'image/svg+xml;charset=utf-8');
  }

  _graphExportPNG() {
    const svg = this._graphSVGText();
    if (!svg) return;
    const { text, W, H } = svg;
    const canvas  = document.createElement('canvas');
    canvas.width  = W * 2;   // 2x for retina
    canvas.height = H * 2;
    const ctx = canvas.getContext('2d');
    ctx.scale(2, 2);

    const img = new Image();
    img.onload = () => {
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, W, H);
      ctx.drawImage(img, 0, 0, W, H);
      canvas.toBlob(blob => this._downloadBlob(blob, `haca-graph-${this._fileDate()}.png`), 'image/png');
    };
    // Fallback: download as SVG if PNG rendering fails
    img.onerror = () => this._graphExportSVG();
    img.src = 'data:image/svg+xml;base64,' + btoa(unescape(encodeURIComponent(text)));
  }
