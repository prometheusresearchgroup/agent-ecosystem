/**
 * Wiggleworm Hub — Client Application
 * 8-bit retro unified dashboard for all WW services.
 */
(function() {
  'use strict';

  const State = {
    services: [],
    departments: {},
    health: {},
    overview: null,
    currentView: 'dashboard',
    token: '',
    claudeHistory: [],
  };

  // ─── API HELPERS ───

  function headers() {
    const h = { 'Content-Type': 'application/json' };
    if (State.token) h['Authorization'] = 'Bearer ' + State.token;
    return h;
  }

  async function hubGet(path) {
    try {
      const r = await fetch(path, { headers: headers() });
      if (!r.ok) return null;
      return await r.json();
    } catch { return null; }
  }

  async function hubPost(path, body) {
    try {
      const r = await fetch(path, { method: 'POST', headers: headers(), body: JSON.stringify(body) });
      return await r.json();
    } catch { return null; }
  }

  async function proxyGet(svcId, path) {
    return hubGet('/api/' + svcId + '/' + path);
  }

  async function proxyPost(svcId, path, body) {
    return hubPost('/api/' + svcId + '/' + path, body);
  }

  // ─── UTILITIES ───

  function esc(s) { return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
  function fmtTime(iso) { return iso ? new Date(iso).toLocaleString() : '-'; }

  function toast(msg, type) {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.className = type || 'ok';
    el.style.display = 'block';
    setTimeout(() => el.style.display = 'none', 3500);
  }

  // ─── INITIALIZATION ───

  async function init() {
    const [svcData, deptData] = await Promise.all([
      hubGet('/hub/services'),
      hubGet('/hub/departments'),
    ]);

    State.services = (svcData && svcData.services) || [];
    State.departments = (deptData && deptData.departments) || {};

    renderSidebar();
    await refreshAll();

    // Route from hash
    const hash = window.location.hash.slice(2);
    if (hash && hash !== 'dashboard') {
      navigate(hash);
    } else {
      navigate('dashboard');
    }

    // Auto-refresh
    setInterval(refreshHealth, 30000);

    // Claude bar
    initClaude();
  }

  async function refreshAll() {
    const data = await hubGet('/hub/overview');
    if (data) {
      State.overview = data;
      State.health = {};
      (data.services || []).forEach(s => {
        State.health[s.id] = s.health || {};
      });
      updateHealthIndicator(data.up, data.total);
      updateSidebarHealth();
    }
  }

  async function refreshHealth() {
    const data = await hubGet('/hub/health');
    if (data) {
      State.health = {};
      (data.services || []).forEach(s => { State.health[s.id] = s; });
      updateHealthIndicator(data.up, data.total);
      updateSidebarHealth();
    }
  }

  function updateHealthIndicator(up, total) {
    const el = document.getElementById('health-count');
    el.textContent = up + '/' + total;
    const ind = document.getElementById('health-indicator');
    ind.className = up === total ? '' : (up >= total - 1 ? 'degraded' : 'critical');
  }

  // ─── NAVIGATION ───

  function navigate(view) {
    State.currentView = view;
    window.location.hash = '/' + view;
    updateSidebarActive();

    const content = document.getElementById('content');
    content.innerHTML = '<div class="loading">LOADING</div>';

    if (view === 'dashboard') {
      renderDashboard();
    } else {
      renderPanel(view);
    }
  }

  // ─── SIDEBAR ───

  function renderSidebar() {
    const nav = document.getElementById('sidebar');
    let html = '<div class="nav-dash active" onclick="Hub.navigate(\'dashboard\')">DASHBOARD</div>';

    // Group services by department
    const byDept = {};
    State.services.forEach(s => {
      const d = s.department || 'other';
      if (!byDept[d]) byDept[d] = [];
      byDept[d].push(s);
    });

    // Render each department
    for (const [deptId, dept] of Object.entries(State.departments)) {
      const svcs = byDept[deptId] || [];
      html += '<div class="nav-section">';
      html += '<div class="nav-dept"><span class="dot" style="background:' + dept.color + '"></span>' + esc(dept.short_name) + '</div>';
      svcs.forEach(s => {
        html += '<div class="nav-item" data-svc="' + s.id + '" onclick="Hub.navigate(\'' + s.id + '\')">';
        html += '<span class="nav-icon">' + esc(s.icon) + '</span>';
        html += '<span>' + esc(s.name) + '</span>';
        html += '<span class="nav-status unknown" data-health="' + s.id + '"></span>';
        html += '</div>';
      });
      html += '</div>';
    }

    nav.innerHTML = html;
  }

  function updateSidebarActive() {
    document.querySelectorAll('.nav-item').forEach(el => {
      el.classList.toggle('active', el.dataset.svc === State.currentView);
    });
    const dash = document.querySelector('.nav-dash');
    if (dash) dash.classList.toggle('active', State.currentView === 'dashboard');
  }

  function updateSidebarHealth() {
    document.querySelectorAll('[data-health]').forEach(el => {
      const svcId = el.dataset.health;
      const h = State.health[svcId];
      el.className = 'nav-status ' + (h ? h.status || 'unknown' : 'unknown');
    });
  }

  // ─── DASHBOARD ───

  async function renderDashboard() {
    if (!State.overview) await refreshAll();
    const data = State.overview;
    if (!data) {
      document.getElementById('content').innerHTML = '<div class="empty">Failed to load dashboard data</div>';
      return;
    }

    let html = '<div class="section-title">SERVICES</div>';
    html += '<div class="dash-grid">';

    (data.services || []).forEach(svc => {
      const h = svc.health || {};
      const status = h.status || 'unknown';
      const summary = svc.summary || {};

      html += '<div class="dash-card" onclick="Hub.navigate(\'' + svc.id + '\')">';
      html += '<div class="dash-card-head">';
      html += '<div class="dash-card-icon">' + esc(svc.icon) + '</div>';
      html += '<div>';
      html += '<div class="dash-card-title">' + esc(svc.name) + '</div>';
      html += '<div style="font-size:11px;color:var(--text-dim)">:' + svc.port + '</div>';
      html += '</div>';
      html += '<div class="dash-card-status ' + status + '">' + status.toUpperCase() + '</div>';
      html += '</div>';
      html += '<div class="dash-card-body">' + renderCardSummary(svc.id, summary) + '</div>';
      html += '</div>';
    });

    html += '</div>';

    // Pending approvals section
    html += await renderDashboardApprovals();

    document.getElementById('content').innerHTML = html;
  }

  function renderCardSummary(svcId, summary) {
    // Extract useful info from summary endpoints
    if (svcId === 'trading_bot') {
      const ov = summary['/overview'];
      if (ov) {
        return '<div class="stat-line"><span>Mode</span><span class="stat-value">' + esc(ov.mode || '?') + '</span></div>'
             + '<div class="stat-line"><span>Positions</span><span class="stat-value">' + (ov.total_open_positions || 0) + '</span></div>';
      }
    }
    if (svcId === 'approval_hub') {
      const q = summary['/queue'];
      if (q) {
        return '<div class="stat-line"><span>Pending</span><span class="stat-value">' + (q.count || 0) + '</span></div>';
      }
    }
    if (svcId === 'book_editor') {
      const p = summary['/projects'];
      if (p && Array.isArray(p.projects)) {
        return '<div class="stat-line"><span>Projects</span><span class="stat-value">' + p.projects.length + '</span></div>';
      }
    }
    if (svcId === 'orchestrator') {
      const r = summary['/runs?limit=5'];
      if (r && Array.isArray(r.runs)) {
        const active = r.runs.filter(x => x.status === 'running').length;
        return '<div class="stat-line"><span>Active Runs</span><span class="stat-value">' + active + '</span></div>';
      }
    }
    if (svcId === 'content_pipeline') {
      const c = summary['/content?limit=5'];
      if (c && Array.isArray(c.content)) {
        return '<div class="stat-line"><span>Items</span><span class="stat-value">' + (c.total || c.content.length) + '</span></div>';
      }
    }
    if (svcId === 'ai_audit') {
      const a = summary['/audits?limit=5'];
      if (a && Array.isArray(a.audits)) {
        const pending = a.audits.filter(x => x.status === 'pending').length;
        return '<div class="stat-line"><span>Pending</span><span class="stat-value">' + pending + '</span></div>';
      }
    }
    if (svcId === 'prometheus_sim') {
      const s = summary['/summary'];
      if (s) {
        return '<div class="stat-line"><span>Hypotheses</span><span class="stat-value">' + (s.hypotheses || 0) + '</span></div>'
             + '<div class="stat-line"><span>Runs</span><span class="stat-value">' + (s.runs || 0) + '</span></div>';
      }
    }
    if (svcId === 'reports') {
      const r = summary['/hub/reports?source=findings'];
      if (r) {
        return '<div class="stat-line"><span>Reports</span><span class="stat-value">' + (r.count || 0) + '</span></div>';
      }
    }
    return '<span style="color:var(--text-dim)">-</span>';
  }

  async function renderDashboardApprovals() {
    const data = await proxyGet('approval_hub', 'queue');
    if (!data || !data.proposals || data.proposals.length === 0) {
      return '';
    }
    let html = '<div class="section-title">PENDING APPROVALS (' + data.count + ')</div>';
    data.proposals.forEach(p => { html += renderApprovalCard(p); });
    return html;
  }

  // ─── PANEL DISPATCH ───

  async function renderPanel(svcId) {
    const svc = State.services.find(s => s.id === svcId);
    if (!svc) {
      document.getElementById('content').innerHTML = '<div class="empty">Unknown service: ' + esc(svcId) + '</div>';
      return;
    }

    const renderer = Panels[svc.panel];
    if (renderer) {
      await renderer(svc);
    } else {
      document.getElementById('content').innerHTML = renderGenericPanel(svc);
    }
  }

  function renderPanelHeader(svc) {
    return '<div class="panel-header">'
      + '<div class="panel-title">' + esc(svc.name) + '</div>'
      + '<div class="panel-badge ' + (svc.autonomous ? 'autonomous' : 'supervised') + '">'
      + (svc.autonomous ? 'AUTONOMOUS' : 'SUPERVISED') + '</div>'
      + '<div style="margin-left:auto;font-size:11px;color:var(--text-dim)">:' + svc.port + '</div>'
      + '</div>';
  }

  function renderGenericPanel(svc) {
    return renderPanelHeader(svc)
      + '<div class="empty">Panel not yet implemented for ' + esc(svc.name) + '</div>';
  }

  // ─── PANELS ───

  const Panels = {
    trading: renderTradingPanel,
    financial: renderFinancialPanel,
    rendering: renderRenderingPanel,
    book_editor: renderBookEditorPanel,
    approvals: renderApprovalsPanel,
    orchestrator: renderOrchestratorPanel,
    content: renderContentPanel,
    audit: renderAuditPanel,
    prometheus: renderPrometheusPanel,
    reports: renderReportsPanel,
  };

  // ── Trading Bot ──
  async function renderTradingPanel(svc) {
    const [overview, positions, pnl] = await Promise.all([
      proxyGet('trading_bot', 'overview'),
      proxyGet('trading_bot', 'positions'),
      proxyGet('trading_bot', 'pnl'),
    ]);

    let html = renderPanelHeader(svc);

    if (!overview) {
      html += '<div class="empty">Trading bot unreachable</div>';
      document.getElementById('content').innerHTML = html;
      return;
    }

    // Mode badge
    html += '<div style="margin-bottom:16px"><span class="panel-badge autonomous">' + esc((overview.mode || '?').toUpperCase()) + ' MODE</span></div>';

    // Side-by-side: Scalper vs Longterm
    html += '<div class="side-by-side">';

    // Scalper pane
    const scalper = overview.scalper || {};
    html += '<div class="side-pane">';
    html += '<div class="side-pane-title">SCALPER</div>';
    html += '<div class="stat-line"><span>Paper Positions</span><span class="stat-value">' + (scalper.paper_positions || 0) + '</span></div>';
    html += '<div class="stat-line"><span>Paper Balance</span><span class="stat-value">$' + fmt(scalper.paper_balance) + '</span></div>';
    html += '<div class="stat-line"><span>Live Positions</span><span class="stat-value">' + (scalper.live_positions || 0) + '</span></div>';
    html += '<div class="stat-line"><span>Live Balance</span><span class="stat-value">$' + fmt(scalper.live_balance) + '</span></div>';
    html += '</div>';

    // Longterm pane
    const longterm = overview.longterm || {};
    html += '<div class="side-pane">';
    html += '<div class="side-pane-title">LONGTERM</div>';
    html += '<div class="stat-line"><span>Paper Positions</span><span class="stat-value">' + (longterm.paper_positions || 0) + '</span></div>';
    html += '<div class="stat-line"><span>Paper Balance</span><span class="stat-value">$' + fmt(longterm.paper_balance) + '</span></div>';
    html += '<div class="stat-line"><span>Live Positions</span><span class="stat-value">' + (longterm.live_positions || 0) + '</span></div>';
    html += '<div class="stat-line"><span>Live Balance</span><span class="stat-value">$' + fmt(longterm.live_balance) + '</span></div>';
    html += '</div>';

    html += '</div>'; // end side-by-side

    // Positions table
    if (positions && Array.isArray(positions.positions) && positions.positions.length > 0) {
      html += '<div class="section-title" style="margin-top:20px">OPEN POSITIONS</div>';
      html += '<table class="retro-table"><thead><tr>';
      html += '<th>ID</th><th>Fund</th><th>Mode</th><th>Dir</th><th>Capital</th><th>Entry</th><th>PnL</th>';
      html += '</tr></thead><tbody>';
      positions.positions.forEach(p => {
        const pnlColor = (p.unrealized_pnl || 0) >= 0 ? 'var(--accent-green)' : 'var(--accent-red)';
        html += '<tr>';
        html += '<td style="font-size:11px">' + esc((p.id || '').slice(0, 8)) + '</td>';
        html += '<td>' + esc(p.fund || '') + '</td>';
        html += '<td>' + esc(p.mode || '') + '</td>';
        html += '<td>' + esc(p.direction || '') + '</td>';
        html += '<td>$' + fmt(p.capital) + '</td>';
        html += '<td>$' + fmt(p.entry_price) + '</td>';
        html += '<td style="color:' + pnlColor + '">$' + fmt(p.unrealized_pnl) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    }

    // P&L summary
    if (pnl) {
      html += '<div class="section-title" style="margin-top:20px">P&L SUMMARY</div>';
      html += '<div class="dash-card-body">';
      html += '<div class="stat-line"><span>Total Realized</span><span class="stat-value" style="color:' + ((pnl.total_realized || 0) >= 0 ? 'var(--accent-green)' : 'var(--accent-red)') + '">$' + fmt(pnl.total_realized) + '</span></div>';
      html += '<div class="stat-line"><span>Total Trades</span><span class="stat-value">' + (pnl.total_trades || 0) + '</span></div>';
      html += '<div class="stat-line"><span>Win Rate</span><span class="stat-value">' + fmt(pnl.win_rate_pct, 1) + '%</span></div>';
      html += '</div>';
    }

    // ── Watchdog Section ──
    const watchdog = await proxyGet('trading_bot', 'watchdog');
    if (watchdog && !watchdog.error) {
      html += '<div class="section-title" style="margin-top:20px">WATCHDOG MONITOR</div>';
      const wdStatus = watchdog.status || 'unknown';
      const wdColor = wdStatus === 'ok' ? 'var(--accent-green)'
        : wdStatus === 'warning' ? 'var(--accent-amber)'
        : wdStatus === 'critical' ? 'var(--accent-red)' : 'var(--text-dim)';
      html += '<div style="margin-bottom:12px">';
      html += '<span class="panel-badge" style="color:' + wdColor + ';border-color:' + wdColor + '">' + wdStatus.toUpperCase() + '</span>';
      html += '<span style="font-size:11px;color:var(--text-dim);margin-left:12px">' + fmtTime(watchdog.timestamp) + '</span>';
      html += '</div>';

      // Summary counts
      const sum = watchdog.summary || {};
      html += '<div class="side-by-side" style="grid-template-columns:1fr 1fr 1fr">';
      html += '<div class="side-pane"><div class="side-pane-title">OK</div>';
      html += '<div style="font-size:24px;color:var(--accent-green);text-align:center">' + (sum.ok || 0) + '</div></div>';
      html += '<div class="side-pane"><div class="side-pane-title">WARNINGS</div>';
      html += '<div style="font-size:24px;color:var(--accent-amber);text-align:center">' + (sum.warnings || 0) + '</div></div>';
      html += '<div class="side-pane"><div class="side-pane-title">CRITICAL</div>';
      html += '<div style="font-size:24px;color:var(--accent-red);text-align:center">' + (sum.criticals || 0) + '</div></div>';
      html += '</div>';

      // Alerts
      if (watchdog.criticals && watchdog.criticals.length > 0) {
        html += renderWatchdogAlerts('CRITICAL ALERTS', watchdog.criticals, 'var(--accent-red)');
      }
      if (watchdog.warnings && watchdog.warnings.length > 0) {
        html += renderWatchdogAlerts('WARNINGS', watchdog.warnings, 'var(--accent-amber)');
      }

      // Category breakdown
      html += '<div class="section-title" style="margin-top:16px">CHECK DETAILS</div>';
      html += '<table class="retro-table"><thead><tr><th>Category</th><th>Check</th><th>Status</th><th>Message</th></tr></thead><tbody>';
      for (const [cat, checks] of Object.entries(watchdog.checks || {})) {
        (checks || []).forEach(function(c) {
          const sc = c.status === 'OK' ? 'var(--accent-green)'
            : c.status === 'WARN' ? 'var(--accent-amber)'
            : c.status === 'CRIT' ? 'var(--accent-red)' : 'var(--text-dim)';
          html += '<tr><td>' + esc(cat) + '</td><td>' + esc(c.name) + '</td>';
          html += '<td style="color:' + sc + '">' + esc(c.status) + '</td>';
          html += '<td style="font-size:11px">' + esc(c.message) + '</td></tr>';
        });
      }
      html += '</tbody></table>';
    }

    document.getElementById('content').innerHTML = html;
  }

  function renderWatchdogAlerts(title, alerts, color) {
    let h = '<div style="margin-top:12px;margin-bottom:8px;font-family:var(--font-retro);font-size:8px;color:' + color + '">' + title + '</div>';
    alerts.forEach(function(a) {
      h += '<div style="padding:4px 8px;border-left:3px solid ' + color + ';margin-bottom:4px;font-size:12px">';
      h += '<strong>' + esc(a.category) + '/' + esc(a.name) + '</strong>: ' + esc(a.message);
      h += '</div>';
    });
    return h;
  }

  // ── Financial Reporting ──
  async function renderFinancialPanel(svc) {
    const health = await proxyGet('financial_reporting', 'health');
    let html = renderPanelHeader(svc);

    if (!health) {
      html += '<div class="empty">Financial Reporting unreachable</div>';
    } else {
      html += '<div class="section-title">SERVICE STATUS</div>';
      html += '<div class="dash-card-body">';
      html += '<div class="stat-line"><span>Status</span><span class="stat-value">' + esc(health.status) + '</span></div>';
      if (health.entities) {
        html += '<div class="stat-line"><span>Entities</span><span class="stat-value">' + health.entities.length + '</span></div>';
        health.entities.forEach(e => {
          html += '<div class="stat-line" style="padding-left:16px"><span>' + esc(e) + '</span></div>';
        });
      }
      html += '</div>';
    }

    html += await renderEmbeddedApprovals('financial');
    document.getElementById('content').innerHTML = html;
  }

  // ── EZ Rendering ──
  async function renderRenderingPanel(svc) {
    const health = await proxyGet('ez_rendering', 'health');
    let html = renderPanelHeader(svc);

    if (!health) {
      html += '<div class="empty">EZ Report Rendering unreachable</div>';
    } else {
      html += '<div class="section-title">RENDER ENGINE</div>';
      html += '<div class="dash-card-body">';
      html += '<div class="stat-line"><span>Status</span><span class="stat-value">' + esc(health.status) + '</span></div>';
      if (health.templates) {
        html += '<div class="stat-line"><span>Templates</span><span class="stat-value">' + health.templates + '</span></div>';
      }
      html += '</div>';
    }

    html += await renderEmbeddedApprovals('rendering');
    document.getElementById('content').innerHTML = html;
  }

  // ── Book Editor ──
  async function renderBookEditorPanel(svc) {
    const projects = await proxyGet('book_editor', 'projects');
    let html = renderPanelHeader(svc);

    if (!projects) {
      html += '<div class="empty">Book Editor unreachable</div>';
      document.getElementById('content').innerHTML = html;
      return;
    }

    html += '<div class="section-title">PROJECTS</div>';
    const list = projects.projects || [];
    if (list.length === 0) {
      html += '<div class="empty">No projects</div>';
    } else {
      list.forEach(proj => {
        html += '<div class="dash-card" style="cursor:default;margin-bottom:10px">';
        html += '<div class="dash-card-head">';
        html += '<div class="dash-card-icon">BOOK</div>';
        html += '<div>';
        html += '<div class="dash-card-title">' + esc(proj.name || proj.id) + '</div>';
        html += '<div style="font-size:11px;color:var(--text-dim)">' + esc(proj.status || '') + '</div>';
        html += '</div>';
        html += '</div>';
        if (proj.documents_count !== undefined) {
          html += '<div class="dash-card-body">';
          html += '<div class="stat-line"><span>Documents</span><span class="stat-value">' + proj.documents_count + '</span></div>';
          if (proj.pending_edits !== undefined) {
            html += '<div class="stat-line"><span>Pending Edits</span><span class="stat-value">' + proj.pending_edits + '</span></div>';
          }
          html += '</div>';
        }
        html += '</div>';
      });
    }

    html += await renderEmbeddedApprovals('book_editor');
    document.getElementById('content').innerHTML = html;
  }

  // ── Approvals ──
  async function renderApprovalsPanel(svc) {
    const [queue, audit] = await Promise.all([
      proxyGet('approval_hub', 'queue'),
      proxyGet('approval_hub', 'audit?limit=50'),
    ]);

    let html = renderPanelHeader(svc);

    // Queue
    html += '<div class="section-title">PENDING QUEUE (' + ((queue && queue.count) || 0) + ')</div>';
    if (queue && queue.proposals && queue.proposals.length > 0) {
      queue.proposals.forEach(p => { html += renderApprovalCard(p); });
    } else {
      html += '<div class="empty">No pending proposals</div>';
    }

    // Audit log
    if (audit && audit.events && audit.events.length > 0) {
      html += '<div class="section-title" style="margin-top:24px">AUDIT LOG</div>';
      html += '<table class="retro-table"><thead><tr>';
      html += '<th>Time</th><th>Event</th><th>Proposal</th><th>Actor</th>';
      html += '</tr></thead><tbody>';
      audit.events.forEach(e => {
        const evtColor = e.event_type === 'approved' ? 'var(--accent-green)'
          : e.event_type === 'rejected' ? 'var(--accent-red)'
          : e.event_type === 'revision_requested' ? 'var(--accent-amber)'
          : 'var(--text-primary)';
        html += '<tr>';
        html += '<td style="font-size:11px">' + fmtTime(e.timestamp) + '</td>';
        html += '<td style="color:' + evtColor + '">' + esc(e.event_type) + '</td>';
        html += '<td style="font-size:11px">' + esc((e.proposal_id || '').slice(0, 8)) + '</td>';
        html += '<td>' + esc(e.actor || '') + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    }

    document.getElementById('content').innerHTML = html;
  }

  // ── Orchestrator ──
  async function renderOrchestratorPanel(svc) {
    const [workflows, runs] = await Promise.all([
      proxyGet('orchestrator', 'workflows'),
      proxyGet('orchestrator', 'runs?limit=20'),
    ]);

    let html = renderPanelHeader(svc);

    // Workflows
    html += '<div class="section-title">WORKFLOWS</div>';
    if (workflows && Array.isArray(workflows.workflows) && workflows.workflows.length > 0) {
      html += '<table class="retro-table"><thead><tr><th>Name</th><th>Steps</th><th>Created</th></tr></thead><tbody>';
      workflows.workflows.forEach(w => {
        html += '<tr><td>' + esc(w.name || w.id) + '</td><td>' + (w.steps_count || '?') + '</td><td style="font-size:11px">' + fmtTime(w.created_at) + '</td></tr>';
      });
      html += '</tbody></table>';
    } else {
      html += '<div class="empty">No workflows defined</div>';
    }

    // Runs
    html += '<div class="section-title" style="margin-top:20px">RECENT RUNS</div>';
    if (runs && Array.isArray(runs.runs) && runs.runs.length > 0) {
      html += '<table class="retro-table"><thead><tr><th>Run</th><th>Workflow</th><th>Status</th><th>Started</th></tr></thead><tbody>';
      runs.runs.forEach(r => {
        const sc = r.status === 'completed' ? 'var(--accent-green)'
          : r.status === 'running' ? 'var(--accent-blue)'
          : r.status === 'failed' ? 'var(--accent-red)'
          : 'var(--accent-amber)';
        html += '<tr>';
        html += '<td style="font-size:11px">' + esc((r.id || '').slice(0, 8)) + '</td>';
        html += '<td>' + esc(r.workflow_name || r.workflow_id || '') + '</td>';
        html += '<td style="color:' + sc + '">' + esc(r.status || '') + '</td>';
        html += '<td style="font-size:11px">' + fmtTime(r.started_at) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    } else {
      html += '<div class="empty">No runs</div>';
    }

    html += await renderEmbeddedApprovals('orchestrator');
    document.getElementById('content').innerHTML = html;
  }

  // ── Content Pipeline ──
  async function renderContentPanel(svc) {
    const data = await proxyGet('content_pipeline', 'content?limit=20');
    let html = renderPanelHeader(svc);

    html += '<div class="section-title">CONTENT</div>';
    if (data && Array.isArray(data.content) && data.content.length > 0) {
      html += '<table class="retro-table"><thead><tr><th>Title</th><th>Type</th><th>Entity</th><th>Status</th><th>Created</th></tr></thead><tbody>';
      data.content.forEach(c => {
        const sc = c.status === 'published' ? 'var(--accent-green)'
          : c.status === 'approved' ? 'var(--accent-blue)'
          : c.status === 'pending_approval' ? 'var(--accent-amber)'
          : 'var(--text-dim)';
        html += '<tr>';
        html += '<td>' + esc(c.title || c.id || '') + '</td>';
        html += '<td>' + esc(c.content_type || '') + '</td>';
        html += '<td>' + esc(c.entity || '') + '</td>';
        html += '<td style="color:' + sc + '">' + esc(c.status || '') + '</td>';
        html += '<td style="font-size:11px">' + fmtTime(c.created_at) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    } else {
      html += '<div class="empty">No content items</div>';
    }

    html += await renderEmbeddedApprovals('content');
    document.getElementById('content').innerHTML = html;
  }

  // ── AI Audit ──
  async function renderAuditPanel(svc) {
    const data = await proxyGet('ai_audit', 'audits?limit=20');
    let html = renderPanelHeader(svc);

    html += '<div class="section-title">AUDITS</div>';
    if (data && Array.isArray(data.audits) && data.audits.length > 0) {
      html += '<table class="retro-table"><thead><tr><th>ID</th><th>Target</th><th>Risk</th><th>Status</th><th>Created</th></tr></thead><tbody>';
      data.audits.forEach(a => {
        const rc = a.risk_level === 'critical' ? 'var(--accent-red)'
          : a.risk_level === 'high' ? 'var(--accent-red)'
          : a.risk_level === 'medium' ? 'var(--accent-amber)'
          : 'var(--accent-green)';
        html += '<tr>';
        html += '<td style="font-size:11px">' + esc((a.id || '').slice(0, 8)) + '</td>';
        html += '<td>' + esc(a.target || a.target_type || '') + '</td>';
        html += '<td style="color:' + rc + '">' + esc(a.risk_level || '-') + '</td>';
        html += '<td>' + esc(a.status || '') + '</td>';
        html += '<td style="font-size:11px">' + fmtTime(a.created_at) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    } else {
      html += '<div class="empty">No audits</div>';
    }

    html += await renderEmbeddedApprovals('audit');
    document.getElementById('content').innerHTML = html;
  }

  // ── Project Prometheus ──
  async function renderPrometheusPanel(svc) {
    const [summary, runs, plots] = await Promise.all([
      proxyGet('prometheus_sim', 'summary'),
      proxyGet('prometheus_sim', 'runs?limit=20'),
      proxyGet('prometheus_sim', 'plots'),
    ]);

    let html = renderPanelHeader(svc);

    if (!summary) {
      html += '<div class="empty">Project Prometheus unreachable</div>';
      document.getElementById('content').innerHTML = html;
      return;
    }

    // Summary stats
    html += '<div class="section-title">SIMULATION STATUS</div>';
    html += '<div class="side-by-side" style="grid-template-columns:1fr 1fr 1fr 1fr">';
    html += '<div class="side-pane"><div class="side-pane-title">HYPOTHESES</div>';
    html += '<div style="font-size:20px;text-align:center;color:var(--accent-cyan)">' + (summary.hypotheses || 0) + '</div></div>';
    html += '<div class="side-pane"><div class="side-pane-title">RUNS</div>';
    html += '<div style="font-size:20px;text-align:center;color:var(--accent-blue)">' + (summary.runs || 0) + '</div></div>';
    html += '<div class="side-pane"><div class="side-pane-title">BATCHES</div>';
    html += '<div style="font-size:20px;text-align:center;color:var(--accent-amber)">' + (summary.batches || 0) + '</div></div>';
    html += '<div class="side-pane"><div class="side-pane-title">PLOTS</div>';
    html += '<div style="font-size:20px;text-align:center;color:var(--accent-green)">' + (summary.plots || 0) + '</div></div>';
    html += '</div>';

    // Verdict breakdown
    if (summary.verdicts && Object.keys(summary.verdicts).length > 0) {
      html += '<div class="section-title" style="margin-top:20px">VERDICTS</div>';
      html += '<div class="dash-card-body">';
      for (const [verdict, count] of Object.entries(summary.verdicts)) {
        const vc = verdict === 'PASS' ? 'var(--accent-green)'
          : verdict === 'FAIL' ? 'var(--accent-red)' : 'var(--accent-amber)';
        html += '<div class="stat-line"><span>' + esc(verdict) + '</span>';
        html += '<span class="stat-value" style="color:' + vc + '">' + count + '</span></div>';
      }
      html += '</div>';
    }

    // Runs table
    html += '<div class="section-title" style="margin-top:20px">RECENT RUNS</div>';
    if (runs && runs.runs && runs.runs.length > 0) {
      html += '<table class="retro-table"><thead><tr>';
      html += '<th>Run ID</th><th>Batch</th><th>Verdict</th><th>Time (s)</th><th>Notes</th>';
      html += '</tr></thead><tbody>';
      runs.runs.forEach(function(r) {
        const vc = r.verdict === 'PASS' ? 'var(--accent-green)'
          : r.verdict === 'FAIL' ? 'var(--accent-red)' : 'var(--accent-amber)';
        html += '<tr>';
        html += '<td style="font-size:11px">' + esc((r.id || '').slice(0, 8)) + '</td>';
        html += '<td>' + esc(r.batch_name || '') + '</td>';
        html += '<td style="color:' + vc + '">' + esc(r.verdict || '-') + '</td>';
        html += '<td>' + (r.execution_time_sec ? Number(r.execution_time_sec).toFixed(3) : '-') + '</td>';
        html += '<td style="font-size:11px;max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc((r.notes || '').slice(0, 80)) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    } else {
      html += '<div class="empty">No runs recorded</div>';
    }

    // Plots gallery
    if (plots && plots.plots && plots.plots.length > 0) {
      html += '<div class="section-title" style="margin-top:20px">PLOTS</div>';
      html += '<div class="dash-grid" style="grid-template-columns:repeat(auto-fill, minmax(300px, 1fr))">';
      plots.plots.forEach(function(p) {
        html += '<div class="dash-card" style="cursor:default;text-align:center">';
        html += '<img src="/api/prometheus_sim/plots/' + encodeURIComponent(p.name) + '" style="max-width:100%;image-rendering:auto" alt="' + esc(p.name) + '">';
        html += '<div style="font-size:10px;color:var(--text-dim);margin-top:6px">' + esc(p.name) + '</div>';
        html += '</div>';
      });
      html += '</div>';
    }

    document.getElementById('content').innerHTML = html;
  }

  // ── Reports Library ──
  async function renderReportsPanel(svc) {
    const data = await hubGet('/hub/reports');
    let html = renderPanelHeader(svc);

    if (!data) {
      html += '<div class="empty">Could not load reports</div>';
      document.getElementById('content').innerHTML = html;
      return;
    }

    // Source filter buttons
    html += '<div style="display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap">';
    html += '<button class="btn btn-action" onclick="Hub.loadReports(null)">ALL</button>';
    for (const [key, label] of Object.entries(data.sources || {})) {
      html += '<button class="btn btn-action" onclick="Hub.loadReports(\'' + key + '\')">' + esc(label).toUpperCase() + '</button>';
    }
    html += '</div>';

    // Reports list
    html += '<div id="reports-list">';
    html += renderReportsList(data.reports || []);
    html += '</div>';

    // Report viewer (hidden by default)
    html += '<div id="report-viewer" style="display:none;margin-top:20px">';
    html += '<button class="btn btn-action" onclick="Hub.closeReport()" style="margin-bottom:12px">&lt; BACK TO LIST</button>';
    html += '<div id="report-title" style="font-family:var(--font-retro);font-size:10px;color:var(--accent-cyan);margin-bottom:12px"></div>';
    html += '<div id="report-content" class="draft-content" style="max-height:600px;overflow-y:auto;white-space:pre-wrap;font-size:12px;line-height:1.6"></div>';
    html += '</div>';

    document.getElementById('content').innerHTML = html;
  }

  function renderReportsList(reports) {
    if (!reports || reports.length === 0) return '<div class="empty">No reports found</div>';
    let html = '<table class="retro-table"><thead><tr>';
    html += '<th>Name</th><th>Source</th><th>Size</th><th>Modified</th>';
    html += '</tr></thead><tbody>';
    reports.forEach(function(r) {
      html += '<tr style="cursor:pointer" onclick="Hub.openReport(\'' + esc(r.source) + '\',\'' + esc(r.filename) + '\')">';
      html += '<td style="color:var(--accent-blue)">' + esc(r.filename) + '</td>';
      html += '<td>' + esc(r.source) + '</td>';
      html += '<td style="font-size:11px">' + (r.size_bytes > 1024 ? Math.round(r.size_bytes / 1024) + ' KB' : r.size_bytes + ' B') + '</td>';
      html += '<td style="font-size:11px">' + fmtTime(r.modified) + '</td>';
      html += '</tr>';
    });
    html += '</tbody></table>';
    return html;
  }

  async function loadReports(source) {
    const url = source ? '/hub/reports?source=' + source : '/hub/reports';
    const data = await hubGet(url);
    if (data) {
      document.getElementById('reports-list').innerHTML = renderReportsList(data.reports || []);
      document.getElementById('report-viewer').style.display = 'none';
      document.getElementById('reports-list').style.display = 'block';
    }
  }

  async function openReport(source, filename) {
    const data = await hubGet('/hub/reports/' + source + '/' + encodeURIComponent(filename));
    if (data) {
      document.getElementById('reports-list').style.display = 'none';
      document.getElementById('report-viewer').style.display = 'block';
      document.getElementById('report-title').textContent = data.title || data.filename;
      const contentEl = document.getElementById('report-content');
      if (data.type === 'json') {
        contentEl.textContent = JSON.stringify(data.content, null, 2);
      } else {
        contentEl.textContent = data.content;
      }
    }
  }

  function closeReport() {
    document.getElementById('report-viewer').style.display = 'none';
    document.getElementById('reports-list').style.display = 'block';
  }

  // ─── APPROVAL CARDS ───

  function renderApprovalCard(p) {
    const isPending = p.status === 'pending';
    const cid = 'comment-' + p.id;
    const bid = 'body-' + p.id;

    let actions = '';
    if (isPending) {
      actions = '<div class="card-actions">'
        + '<textarea class="card-comment" id="' + cid + '" placeholder="Comment..."></textarea>'
        + '<button class="btn btn-approve" onclick="Hub.approvalAction(\'' + p.id + '\',\'approve\',\'' + cid + '\')">APPROVE</button>'
        + '<button class="btn btn-reject" onclick="Hub.approvalAction(\'' + p.id + '\',\'reject\',\'' + cid + '\')">REJECT</button>'
        + '<button class="btn btn-revise" onclick="Hub.approvalAction(\'' + p.id + '\',\'revise\',\'' + cid + '\')">REVISE</button>'
        + '</div>';
    } else if (p.reviewed_by) {
      actions = '<div style="font-size:11px;color:var(--text-dim);margin-top:8px">'
        + 'Reviewed by ' + esc(p.reviewed_by) + ' at ' + fmtTime(p.reviewed_at)
        + (p.reviewer_comment ? '<br>' + esc(p.reviewer_comment) : '')
        + '</div>';
    }

    return '<div class="approval-card ' + (p.status || '') + '">'
      + '<div class="card-head" onclick="Hub.toggleCard(\'' + p.id + '\')">'
      + '<span class="card-entity-badge">' + esc(p.entity || '') + '</span>'
      + '<span class="card-bot">' + esc(p.bot_name || '') + '</span>'
      + '<span class="card-type">' + esc(p.output_type || '') + '</span>'
      + '<span class="card-status-badge ' + (p.status || '') + '">' + esc((p.status || '').replace('_', ' ')) + '</span>'
      + '<span class="card-time">' + fmtTime(p.created_at) + '</span>'
      + '</div>'
      + '<div class="card-body' + (isPending ? ' open' : '') + '" id="' + bid + '">'
      + '<div class="draft-label">DRAFT CONTENT</div>'
      + '<div class="draft-content">' + esc(p.draft_content || '') + '</div>'
      + actions
      + '</div>'
      + '</div>';
  }

  async function renderEmbeddedApprovals(panelId) {
    // Map panel to likely bot names for filtering
    const botMap = {
      financial: ['financial_bot', 'finance_bot'],
      rendering: ['rendering_bot', 'report_bot'],
      book_editor: ['book_editor', 'book_bot', 'editor_bot'],
      orchestrator: ['orchestrator', 'orchestrator_bot'],
      content: ['content_bot', 'content_pipeline'],
      audit: ['audit_bot', 'audit_lead', 'ai_audit'],
    };

    const data = await proxyGet('approval_hub', 'queue');
    if (!data || !data.proposals) return '';

    const names = botMap[panelId] || [];
    const filtered = data.proposals.filter(p =>
      names.some(n => (p.bot_name || '').toLowerCase().includes(n))
    );

    if (filtered.length === 0) return '';

    let html = '<div class="section-title" style="margin-top:24px">PENDING APPROVALS (' + filtered.length + ')</div>';
    filtered.forEach(p => { html += renderApprovalCard(p); });
    return html;
  }

  // ─── APPROVAL ACTIONS ───

  async function approvalAction(proposalId, action, commentId) {
    const comment = document.getElementById(commentId)?.value || '';
    const resp = await proxyPost('approval_hub', 'proposal/' + proposalId + '/' + action, {
      reviewed_by: 'jonathan',
      comment: comment || null,
    });

    if (resp && !resp.error) {
      toast(action.toUpperCase() + ' done', 'ok');
      // Re-render current view
      if (State.currentView === 'dashboard') renderDashboard();
      else renderPanel(State.currentView);
    } else {
      toast('Failed: ' + ((resp && resp.detail) || 'error'), 'err');
    }
  }

  function toggleCard(id) {
    const el = document.getElementById('body-' + id);
    if (el) el.classList.toggle('open');
  }

  // ─── CLAUDE BAR ───

  function initClaude() {
    const input = document.getElementById('claude-input');
    const btn = document.getElementById('claude-send');
    const bar = document.getElementById('claude-bar');

    btn.onclick = sendClaude;
    input.onkeydown = (e) => { if (e.key === 'Enter') sendClaude(); };
    input.onfocus = () => bar.classList.add('expanded');
  }

  async function sendClaude() {
    const input = document.getElementById('claude-input');
    const msg = input.value.trim();
    if (!msg) return;

    appendClaude('user', msg);
    input.value = '';

    const resp = await hubPost('/hub/claude', { message: msg });
    if (resp && resp.response) {
      appendClaude('assistant', resp.response);
    } else {
      appendClaude('assistant', 'Error: no response from server.');
    }
  }

  function appendClaude(role, text) {
    const container = document.getElementById('claude-messages');
    const bar = document.getElementById('claude-bar');
    bar.classList.add('expanded');

    const div = document.createElement('div');
    div.className = 'claude-msg ' + role;
    div.textContent = text;
    container.appendChild(div);
    container.scrollTop = container.scrollHeight;

    State.claudeHistory.push({ role, text });
  }

  // ─── FORMAT HELPERS ───

  function fmt(n, decimals) {
    if (n === null || n === undefined) return '-';
    return Number(n).toFixed(decimals !== undefined ? decimals : 2);
  }

  // ─── PUBLIC API ───

  window.Hub = {
    navigate,
    setToken: (t) => { State.token = t; },
    approvalAction,
    toggleCard,
    loadReports,
    openReport,
    closeReport,
  };

  // ─── BOOT ───

  document.addEventListener('DOMContentLoaded', init);
  window.onhashchange = () => {
    const hash = window.location.hash.slice(2);
    if (hash && hash !== State.currentView) navigate(hash);
  };

})();
