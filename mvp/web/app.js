/* PaperGap Research MVP - local-only frontend.
   No external requests, no CDN, no mock analysis results. */
(function () {
  'use strict';

  const RULESET = 'pg-rules-0.1';
  const APP_VERSION = 'mvp-0.9.2';
  const MAX_PAPERS = 30;
  const MAX_PROJECTS = 20;
  const MAX_PROJECT_BYTES = 300 * 1024 * 1024;
  const MAX_PROJECT_PAGES = 1500;
  const MAX_SELECTED_GAPS = 3;
  const TYPE_OPTIONS = ['全部类型', '方法缺口', '数据缺口', '理论缺口', '应用缺口', '交叉缺口'];
  const CONF_OPTIONS = ['全部置信度', '高', '中', '低'];
  const TOUR_KEY = 'pg_tour_done_v08';
  const GLOSSARY = {
    gap_type: {
      title: '缺口类型（Gap type）',
      body: '理论缺口：现有理论冲突/解释不足；方法缺口：方法在数据、场景、规模或鲁棒性上受限；数据缺口：数据/标注/基准缺失；应用缺口：方法尚未用于某场景；交叉缺口：两个方向缺少连接。类型由证据句中的线索词与主题规则判断，可在缺口详情查看判断依据。',
    },
    confidence: {
      title: '置信度（Confidence）',
      body: '高：≥3 篇独立文献 + ≥2 条直接证据 + 跨文献一致；中：2 篇文献或 1 条跨文献证据；低：刚满足正式门槛但证据间接，不进入 Top 5 优先位。置信度是证据强度的汇总，不代表选题价值。',
    },
    strength: {
      title: '证据强度（Evidence strength）',
      body: '高：原文直引 + 页码 + 跨文献 + 直接指出局限；中：原文直引 + 页码，但间接/隐含；低：转述或间接，不满足正式缺口门槛。每条证据都能回到上传 PDF 的页码与原文。',
    },
    formal: {
      title: '正式缺口 / 待验证假设',
      body: '正式缺口：≥2 篇独立文献（或跨文献证据）且 ≥1 条可定位证据，可生成正式选题；待验证假设：只有单篇线索或证据不足，仅用于提示补文献，不进入 Top 5，也不能生成正式选题。',
    },
    feasibility: {
      title: '可行性四维（Feasibility）',
      body: '数据、方法、时间、能力四个维度分别取 high/medium/low，综合可行性取最低维度。它只根据你填写的研究方向与证据数量做规则提示，开题前仍需核验数据许可、算力与时间。',
    },
    risk: {
      title: '风险四类（Risk）',
      body: '技术、数据、伦理、时间四类，每类 high/medium/low + 说明，综合风险取最高风险类别。伦理风险只在出现医疗、用户数据、隐私等线索时提高；最终仍需按机构规范审查。',
    },
    metadata: {
      title: '摘要级 / 未验证（Metadata-only）',
      body: '只粘贴题录（标题、作者、年份、期刊、DOI、摘要）而没有全文时，标记为“摘要级/未验证”。它不会产生证据、缺口或选题，也不能进入正式证据；上传全文后才会参与分析。',
    },
    evidence: {
      title: '证据定位（Evidence location）',
      body: '每条证据保存文献、页码、原文、字符起止位置与 quote_hash。“定位原文”会显示该页文本并高亮对应片段；“打开 PDF 第 N 页”使用浏览器内置 PDF 查看器，不依赖外部 PDF.js。定位失败会明确给出原因，不伪造位置。',
    },
    preserve: {
      title: '重算时保留编辑',
      body: '重新分析默认 preserve_edits=true：按归一化标题/关键词/类型回填缺口勾选与备注；按选题标题+缺口回填已编辑论证卡（保留字段、edited_at 与编辑历史）；提纲章节仍有效则保留，失效证据会被剔除并标过期。匹配不到的项会在回执中说明。',
    },
    quota: {
      title: '配额与并发（Quota & concurrency）',
      body: '每个项目 ≤30 篇、单文件 ≤50MB、项目总量 ≤300MB 且 ≤1500 页；每个工作区 ≤20 个活跃项目；同一工作区同一时间只允许 1 个分析任务。超限会返回明确错误码与恢复动作；分析另有 15 分钟硬超时，超时保留已完成部分。',
    },
  };

  const state = {
    token: '',
    projects: [],
    project: null,
    screen: 'home',
    step: 1,
    gapView: 'top',
    gapType: '全部类型',
    gapConf: '全部置信度',
    openWhy: new Set(),
    activeGapId: null,
    activeTopicId: null,
    activePaperId: null,
    wsTab: 'gaps',
    wsDetailType: 'gap',
    analyzing: false,
    analysisTimer: null,
    analysisStatus: null,
    partialNotice: '',
    preservedNotice: '',
    uploadBusy: false,
    pendingFiles: [],
    pendingFields: {},
    uploadSimilar: [],
    pendingMetadata: null,
    metadataSimilar: [],
    topicsBusy: false,
    argumentBusy: false,
    outlineBusy: false,
    demoBusy: false,
    uploadErrors: [],
    directionTimer: null,
    argumentTimer: null,
    argumentDirty: false,
    argumentRevision: 0,
    outlineDirty: false,
    exportKind: 'report',
    exportLoading: false,
    exportError: '',
    exportCache: {},
    exportRequest: 0,
    modalProjectId: null,
    modalPaperId: null,
    modalPaperStatus: '',
    metadataPaperId: '',
    workspaceInvalid: false,
    recoverReason: '',
    deleteScope: '',
    deleteId: '',
    deleteName: '',
    tourStep: 0,
    locateRequest: 0,
  };

  const $ = (selector, root) => (root || document).querySelector(selector);
  const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
    });
  }

  function attr(value) {
    return esc(value);
  }

  function formatDate(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (isNaN(date.getTime())) return String(value).slice(0, 16).replace('T', ' ');
    return date.toLocaleString('zh-CN', {
      year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hour12: false,
    });
  }

  function truncate(value, limit) {
    const text = String(value == null ? '' : value);
    return text.length > limit ? text.slice(0, limit).trimEnd() + '…' : text;
  }

  function statusLabel(status) {
    const map = {
      empty: '空项目',
      papers_ready: '文献待分析',
      analyzed: '已完成分析',
      analyzed_no_evidence: '未抽到线索',
      topics_ready: '候选选题已生成',
      argument_ready: '论证卡已生成',
      outline_ready: '提纲已生成',
      needs_reanalysis: '结果待重算',
    };
    return map[status] || status || '未开始';
  }

  function paperStatus(paper) {
    const map = {
      parsed: { label: '已解析 · ' + (paper.page_count || 0) + ' 页', cls: 'ok' },
      pending: { label: '等待解析', cls: '' },
      error: { label: '解析失败', cls: 'bad' },
      encrypted: { label: '已加密', cls: 'warn' },
      no_text: { label: '无文本层', cls: 'warn' },
      metadata: { label: '摘要级 · 未验证', cls: 'warn' },
    };
    return map[paper.status] || { label: paper.status || '未知', cls: '' };
  }

  function levelLabel(level) {
    return ({ high: '高', medium: '中', low: '低' })[level] || level || '—';
  }

  function riskLevelLabel(level) {
    return ({ high: '高', medium: '中', low: '低' })[level] || level || '—';
  }

  function receiptLabel(key) {
    const map = {
      projects: '项目', papers: '文献', pages: '页面', evidence: '证据',
      gaps: '缺口', topics: '选题', arguments: '论证卡', outlines: '提纲', files: '文件',
    };
    return map[key] || key;
  }

  function setToken(token) {
    if (!token) return;
    state.token = token;
    try { localStorage.setItem('pg_workspace_token', token); } catch (e) { /* private mode */ }
  }

  function loadStoredToken() {
    try { return localStorage.getItem('pg_workspace_token') || ''; } catch (e) { return ''; }
  }

  function setSaveStatus(kind, text) {
    const el = $('#save-status');
    if (!el) return;
    el.className = 'pill ' + ({ saved: 'ok', saving: '', unsaved: 'warn', error: 'bad' }[kind] || '');
    el.textContent = text || {
      saved: '本地已保存', saving: '保存中…', unsaved: '有未保存修改', error: '保存失败',
    }[kind] || '';
  }

  let toastTimer = null;
  function toast(message, kind) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = message;
    el.className = 'toast show' + (kind ? ' ' + kind : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.className = 'toast'; }, kind === 'error' ? 5200 : 3200);
  }

  class ApiError extends Error {
    constructor(message, code, status, extra) {
      super(message);
      this.code = code || 'error';
      this.status = status || 0;
      this.extra = extra || {};
    }
  }

  async function api(path, options) {
    options = options || {};
    const headers = Object.assign({}, options.headers || {});
    if (state.token) headers['X-Workspace-Token'] = state.token;
    let body = options.body;
    if (options.json !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(options.json);
    }
    let response;
    try {
      response = await fetch(path, {
        method: options.method || (body ? 'POST' : 'GET'),
        headers: headers,
        body: body,
        cache: 'no-store',
      });
    } catch (e) {
      throw new ApiError('无法连接本地服务。请确认 python3 mvp/server.py 仍在运行。', 'network_error', 0);
    }
    const headerToken = response.headers.get('X-Workspace-Token');
    if (headerToken) setToken(headerToken);
    let data = null;
    const contentType = response.headers.get('Content-Type') || '';
    try {
      if (contentType.indexOf('application/json') >= 0) {
        data = await response.json();
      } else {
        data = await response.text();
      }
    } catch (e) {
      data = null;
    }
    if (!response.ok) {
      const error = data && data.error ? data.error : {};
      if (response.status === 401 && error.code === 'invalid_workspace') {
        markWorkspaceInvalid(error.message);
      }
      throw new ApiError(
        error.message || ('请求失败（HTTP ' + response.status + '）'),
        error.code,
        response.status,
        data && typeof data === 'object' ? data : {}
      );
    }
    return data;
  }

  function writeHash(view) {
    if (!state.project) {
      history.replaceState(null, '', location.pathname + location.search);
      return;
    }
    const suffix = view === 'workspace' ? '&view=workspace' : '';
    history.replaceState(null, '', '#project=' + encodeURIComponent(state.project.id) + suffix);
  }

  function parseHash() {
    const raw = location.hash.replace(/^#/, '');
    if (!raw) return {};
    const params = new URLSearchParams(raw);
    return {
      projectId: params.get('project') || '',
      view: params.get('view') || '',
      workspace: params.get('workspace') || '',
    };
  }

  function markWorkspaceInvalid(message) {
    state.workspaceInvalid = true;
    state.recoverReason = message || '工作区链接无效或已失效。';
    state.project = null;
    state.analyzing = false;
    stopAnalysisPolling();
    closeModal();
    const reason = $('#recover-reason');
    if (reason) reason.textContent = state.recoverReason +
      ' 本工具不提供账号找回；可以新建工作区，或回到首页重新开始。';
    showScreen('recover');
  }

  async function clearWorkspaceAndReload() {
    // The stale token may live in the HttpOnly cookie, which JS cannot clear.
    // Ask the server for a fresh anonymous workspace so the recovery action
    // cannot loop back into the "invalid workspace" page.
    try { localStorage.removeItem('pg_workspace_token'); } catch (e) { /* ignore */ }
    state.token = '';
    try {
      const response = await fetch('/api/workspace/new', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
        cache: 'no-store',
      });
      if (response.ok) {
        const data = await response.json();
        if (data && data.token) setToken(data.token);
      }
    } catch (e) { /* server unavailable: fall through to reload */ }
    location.replace(location.pathname + location.search);
  }

  async function copyWorkspaceLink() {
    try {
      const data = await api('/api/workspace');
      const link = (data && data.link) || '';
      if (!link) throw new Error('工作区链接不可用');
      if (navigator.clipboard && navigator.clipboard.writeText) {
        try {
          await navigator.clipboard.writeText(link);
          toast('工作区链接已复制。在其他浏览器打开即可恢复项目。', 'success');
          return;
        } catch (clipboardError) {
          showLinkModal(link);
          toast('浏览器未允许自动复制，已显示链接供手动复制。', 'error');
          return;
        }
      }
      showLinkModal(link);
    } catch (e) {
      if (e.code === 'invalid_workspace') return;
      toast(e.message || '无法生成工作区链接。', 'error');
    }
  }

  function showLinkModal(link) {
    showModal({
      title: '复制工作区链接',
      subtitle: '链接包含工作区 token，请勿公开发布。',
      body: '<div class="notice warn">当前浏览器不支持自动复制，请手动选中下面的链接复制：</div>' +
        '<div class="link-box"><input id="workspace-link-input" value="' + attr(link) + '" readonly></div>',
      footer: '<button class="btn ghost" data-action="close-modal">关闭</button>',
    });
    setTimeout(() => {
      const input = $('#workspace-link-input');
      if (input) { input.focus(); input.select(); }
    }, 20);
  }

  function showScreen(name) {
    state.screen = name;
    $$('.screen').forEach(el => el.classList.toggle('active', el.id === 'screen-' + name));
    $('#home-button').classList.toggle('hidden', name === 'home' || !state.project);
    window.scrollTo({ top: 0, behavior: 'instant' });
  }

  function projectStatusBadge(status) {
    if (status === 'needs_reanalysis') return '<span class="pill warn">待重算</span>';
    if (status === 'analyzed' || status === 'topics_ready' || status === 'argument_ready' || status === 'outline_ready') {
      return '<span class="pill ok">已分析</span>';
    }
    if (status === 'analyzed_no_evidence') return '<span class="pill warn">无线索</span>';
    return '<span class="pill">' + esc(statusLabel(status)) + '</span>';
  }

  function currentGap() {
    if (!state.project) return null;
    return (state.project.gaps || []).find(g => g.id === state.activeGapId) || null;
  }

  function currentTopic() {
    if (!state.project) return null;
    return (state.project.topics || []).find(t => t.id === state.activeTopicId) || null;
  }

  function parsedPapers() {
    return ((state.project && state.project.papers) || []).filter(p => p.status === 'parsed');
  }

  function hasAnalysis() {
    return !!(state.project && state.project.analysis &&
      (state.project.analysis.analyzed_at || ((state.project.evidence || []).length > 0)));
  }

  function evidenceForGap(gap) {
    if (!gap) return [];
    return gap.evidence || [];
  }

  function evidenceByPaper(paperId) {
    return ((state.project && state.project.evidence) || []).filter(e => e.paper_id === paperId);
  }

  function citation(ev) {
    return '《' + (ev.paper_title || ev.filename || '未命名文献') + '》第' + ev.page_no + '页';
  }

  function shortQuote(ev, limit) {
    return truncate(ev.sentence, limit || 150);
  }

  // ---------------------------------------------------------------------
  // Bootstrap
  // ---------------------------------------------------------------------
  document.addEventListener('DOMContentLoaded', init);

  async function init() {
    state.token = loadStoredToken();
    bindEvents();
    const appVersion = $('#app-version');
    if (appVersion) appVersion.textContent = APP_VERSION;
    const footerSpans = $$('.site-foot > span');
    const rules = footerSpans.length ? footerSpans[footerSpans.length - 1] : null;
    if (rules) rules.textContent = '本地离线 MVP · 规则引擎 ' + RULESET + ' · 结果需人工复核';
    detectBrowserSupport();
    const hash = parseHash();
    if (hash.workspace) {
      await attachWorkspace(hash.workspace);
      if (state.workspaceInvalid) return;
    } else {
      try {
        await loadProjects();
      } catch (e) {
        if (!state.workspaceInvalid) {
          const box = $('#home-projects');
          if (box) box.innerHTML = '<div class="notice bad">' + esc(e.message) + '</div>';
        }
      }
      if (state.workspaceInvalid) return;
    }
    if (hash.projectId) {
      try {
        await openProject(hash.projectId, hash.view === 'workspace' ? 'workspace' : 'wizard');
      } catch (e) {
        if (e.code === 'invalid_workspace') return;
        toast(e.message, 'error');
        showScreen('home');
        history.replaceState(null, '', location.pathname + location.search);
      }
    } else {
      showScreen('home');
    }
  }

  async function attachWorkspace(token) {
    try {
      const data = await api('/api/workspace/attach', {
        method: 'POST',
        json: { token: token },
      });
      setToken((data && data.token) || token);
      state.projects = (data && data.projects) || [];
      state.workspaceInvalid = false;
      history.replaceState(null, '', location.pathname + location.search);
      showScreen('home');
      renderHomeProjects();
      toast('工作区已恢复，可继续使用该项目列表。', 'success');
    } catch (e) {
      if (e.code === 'invalid_workspace') {
        markWorkspaceInvalid(e.message);
        return;
      }
      toast(e.message || '工作区恢复失败。', 'error');
    }
  }

  async function loadProjects() {
    const data = await api('/api/projects');
    state.projects = (data && data.projects) || [];
    if (state.screen === 'home' || state.workspaceInvalid) renderHomeProjects();
  }

  function renderHomeProjects() {
    const box = $('#home-projects');
    if (!box || state.workspaceInvalid) return;
    const sub = $('#home-project-sub');
    const count = state.projects.length;
    if (sub) {
      sub.textContent = '活跃项目 ' + count + ' / ' + MAX_PROJECTS +
        '；项目只保存在当前浏览器的匿名工作区。可用“复制工作区链接”在其他浏览器恢复。';
    }
    const limitNotice = count >= MAX_PROJECTS
      ? '<div class="notice warn"><strong>已达活跃项目上限（' + MAX_PROJECTS + ' 个）。</strong>' +
        '请先删除不再需要的项目，再新建或打开示例项目。本项目不做归档，只做删除。</div>'
      : '';
    if (!state.projects.length) {
      box.innerHTML = limitNotice + [
        '<div class="empty">',
        '<strong>还没有项目</strong>',
        '<p>新建一个空项目，上传 3–5 篇文本层 PDF 开始；也可以先打开示例项目，直接体验完整闭环。也可以只粘贴题录（摘要级/未验证）。</p>',
        '<div class="empty-actions">',
        '<button class="btn primary" data-action="new-project">新建项目</button>',
        '<button class="btn" data-action="open-example">打开示例项目</button>',
        '</div></div>',
      ].join('');
      return;
    }
    box.innerHTML = limitNotice + state.projects.map(p => {
      const count = p.paper_count || 0;
      const formal = p.formal_count || 0;
      const evidence = p.evidence_count || 0;
      return [
        '<div class="project-row">',
        '<button class="project-main" data-action="open-project" data-id="' + attr(p.id) + '">',
        '<span class="project-name">' + esc(p.name) + '</span>',
        '<span class="project-meta">',
        projectStatusBadge(p.status),
        '<span>' + count + ' 篇文献</span>',
        '<span>' + evidence + ' 条证据</span>',
        '<span>' + formal + ' 条正式缺口</span>',
        '<span>更新于 ' + esc(formatDate(p.updated_at)) + '</span>',
        '</span></button>',
        '<span class="project-actions">',
        '<button class="btn tiny" data-action="rename-project" data-project-id="' + attr(p.id) + '" data-project-name="' + attr(p.name) + '">改名</button>',
        '<button class="btn tiny danger" data-action="delete-project" data-project-id="' + attr(p.id) + '" data-project-name="' + attr(p.name) + '">删除</button>',
        '</span></div>',
      ].join('');
    }).join('');
  }

  function bindEvents() {
    document.addEventListener('click', handleClick);
    document.addEventListener('change', handleChange);
    document.addEventListener('input', handleInput);
    document.addEventListener('dragover', handleDragOver);
    document.addEventListener('dragleave', handleDragLeave);
    document.addEventListener('drop', handleDrop);
    document.addEventListener('keydown', handleKeydown);
    const fileInput = $('#file-input');
    if (fileInput) fileInput.addEventListener('change', handleFileInput);
  }

  async function openProject(id, view) {
    setSaveStatus('saving', '载入中…');
    const project = await api('/api/projects/' + encodeURIComponent(id));
    state.project = project;
    state.uploadErrors = [];
    state.pendingFiles = [];
    state.partialNotice = '';
    state.preservedNotice = '';
    state.analysisStatus = null;
    state.workspaceInvalid = false;
    state.argumentDirty = false;
    state.outlineDirty = false;
    state.gapView = 'top';
    state.gapType = '全部类型';
    state.gapConf = '全部置信度';
    state.openWhy = new Set();
    state.activeGapId = firstGapId(project);
    state.activeTopicId = (project.argument && project.argument.topic_id) ||
      ((project.topics || []).find(t => t.selected) || {}).id || null;
    state.activePaperId = null;
    state.wsDetailType = 'gap';
    state.wsTab = 'gaps';
    state.step = rememberedStep(project);
    setSaveStatus('saved');
    if (view === 'workspace') {
      await enterWorkspace();
    } else {
      showScreen('wizard');
      writeHash('wizard');
      renderWizard();
      maybeStartTour();
    }
  }

  function firstGapId(project) {
    const formal = (project.gaps || []).find(g => g.formal);
    return (formal || (project.gaps || [])[0] || {}).id || null;
  }

  function rememberedStep(project) {
    try {
      const saved = Number(localStorage.getItem('pg_step_' + project.id));
      if (saved >= 1 && saved <= 4) return saved;
    } catch (e) { /* ignore */ }
    const status = project.status;
    if (project.argument) return 4;
    if ((project.topics || []).length) return 4;
    if (project.analysis && project.analysis.analyzed_at) return 3;
    if ((project.papers || []).length) return 2;
    return 1;
  }

  function persistStep(project, step) {
    try { localStorage.setItem('pg_step_' + project.id, String(step)); } catch (e) { /* ignore */ }
  }

  function newProjectModal() {
    showModal({
      title: '新建选题项目',
      subtitle: '项目名可随时修改；不会创建账号，也不会联网。',
      body: [
        '<div class="field">',
        '<label for="new-project-name">项目名</label>',
        '<input class="input" id="new-project-name" maxlength="80" value="未命名选题项目" autocomplete="off">',
        '<div class="hint">建议用研究对象或方向命名，例如“时序图鲁棒性开题”。</div>',
        '</div>',
      ].join(''),
      footer: '<button class="btn ghost" data-action="close-modal">取消</button>' +
        '<button class="btn primary" data-action="confirm-new-project">创建项目</button>',
    });
    setTimeout(() => {
      const input = $('#new-project-name');
      if (input) { input.focus(); input.select(); }
    }, 20);
  }

  function showProjectLimit(error) {
    showModal({
      title: '活跃项目已达上限',
      subtitle: '每个匿名工作区最多 ' + MAX_PROJECTS + ' 个活跃项目。',
      body: '<div class="notice warn"><strong>' + esc(error.message || ('最多 ' + MAX_PROJECTS + ' 个项目。')) + '</strong></div>' +
        '<p class="small">请先删除不再需要的项目。MVP 只提供删除，不提供归档；删除不可在应用内撤销，建议先导出需要的内容。</p>' +
        '<div class="notice info">也可以在首页复制工作区链接备份到其他浏览器；不同工作区各自计算上限。</div>',
      footer: '<button class="btn ghost" data-action="close-modal">知道了</button>' +
        '<button class="btn" data-action="go-home">去删除项目</button>',
    });
  }

  async function createProject() {
    const input = $('#new-project-name');
    const name = input ? input.value.trim() : '未命名选题项目';
    if (!name) { toast('请填写项目名。', 'error'); return; }
    try {
      setSaveStatus('saving', '创建中…');
      const project = await api('/api/projects', { json: { name: name } });
      closeModal();
      state.project = project;
      state.step = 1;
      state.uploadErrors = [];
      state.pendingFiles = [];
      state.partialNotice = '';
      state.preservedNotice = '';
      state.outlineDirty = false;
      persistStep(project, 1);
      showScreen('wizard');
      writeHash('wizard');
      setSaveStatus('saved');
      renderWizard();
      await loadProjects();
      maybeStartTour();
    } catch (e) {
      setSaveStatus('error');
      if (e.code === 'project_limit') {
        closeModal();
        showProjectLimit(e);
      } else {
        toast(e.message, 'error');
      }
    }
  }

  async function openDemo() {
    if (state.demoBusy) return;
    state.demoBusy = true;
    toast('正在创建示例项目：解析示例 PDF 并跑规则引擎…');
    try {
      const project = await api('/api/demo', { json: {} });
      state.project = project;
      state.step = 4;
      state.activeGapId = firstGapId(project);
      state.activeTopicId = (project.argument && project.argument.topic_id) || null;
      state.uploadErrors = [];
      state.argumentDirty = false;
      state.outlineDirty = false;
      setSaveStatus('saved');
      showScreen('wizard');
      writeHash('wizard');
      renderWizard();
      await loadProjects();
      toast('示例项目已就绪，可直接查看选题与导出报告。', 'success');
      maybeStartTour();
    } catch (e) {
      if (e.code === 'project_limit') {
        showProjectLimit(e);
      } else {
        toast(e.message, 'error');
      }
    } finally {
      state.demoBusy = false;
    }
  }

  function showModal(options) {
    const root = $('#modal-root');
    if (!root) return;
    root.innerHTML = [
      '<div class="modal-overlay" data-action="modal-backdrop">',
      '<div class="modal' + (options.wide ? ' wide' : '') + '" role="dialog" aria-modal="true" aria-labelledby="modal-title">',
      '<div class="modal-head"><div><h3 id="modal-title">' + esc(options.title || '') + '</h3>',
      options.subtitle ? '<p>' + esc(options.subtitle) + '</p>' : '',
      '</div><button class="modal-close" data-action="close-modal" aria-label="关闭">×</button></div>',
      '<div class="modal-body">' + (options.body || '') + '</div>',
      options.footer ? '<div class="modal-foot">' + options.footer + '</div>' : '',
      '</div></div>',
    ].join('');
  }

  function closeModal() {
    const root = $('#modal-root');
    if (root) root.innerHTML = '';
    state.modalProjectId = null;
    state.modalPaperId = null;
    state.modalPaperStatus = '';
    state.metadataPaperId = '';
    state.exportRequest += 1;
    state.locateRequest += 1;
  }

  function showReceiptModal(title, receipt) {
    if (!receipt) return;
    const counts = receipt.deleted || {};
    const order = ['projects', 'papers', 'pages', 'files', 'evidence', 'gaps', 'topics', 'arguments', 'outlines'];
    const grid = order.map(key => {
      const value = Number(counts[key]) || 0;
      if (!value) return '';
      return '<div><b>' + value + '</b>' + esc(receiptLabel(key)) + '</div>';
    }).join('');
    showModal({
      title: title || '删除回执',
      subtitle: '删除已完成；以下是本次删除范围与计数。',
      body: '<div class="receipt"><h4>已删除计数</h4>' +
        (grid ? '<div class="receipt-grid">' + grid + '</div>' : '<p class="small">没有需要删除的记录。</p>') +
        '<div class="receipt-scope"><strong>范围：</strong>' + esc(receipt.scope || '—') + '</div>' +
        '<div class="receipt-note"><strong>备份：</strong>' + esc(receipt.backup_note || '本地 MVP 不保留备份。') + '</div>' +
        '<div class="receipt-note"><strong>第三方：</strong>' + esc(receipt.third_party_note || '本地无第三方服务日志。') + '</div>' +
        '</div>',
      footer: '<button class="btn primary" data-action="close-modal">知道了</button>',
    });
  }

  function openDeleteAnalysisModal() {
    if (!state.project) return;
    if (!hasAnalysis()) { toast('当前没有分析结果可删除。', 'error'); return; }
    showModal({
      title: '删除本次分析结果',
      subtitle: '保留文献与方向设定；只删除派生成果。',
      body: '<div class="notice warn"><strong>将删除：</strong>证据、缺口、候选选题、论证卡、综述提纲。</div>' +
        '<div class="notice info"><strong>会保留：</strong>已上传 PDF、逐页文本、文献元数据、方向设定。' +
        '删除后项目回到“文献待分析”，可重新分析；缺口备注与编辑将无法恢复。</div>',
      footer: '<button class="btn ghost" data-action="close-modal">取消</button>' +
        '<button class="btn danger" data-action="confirm-delete-analysis">确认删除分析结果</button>',
    });
  }

  async function confirmDeleteAnalysis() {
    if (!state.project) { closeModal(); return; }
    try {
      const project = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/analysis', {
        method: 'DELETE',
      });
      state.project = project;
      state.activeGapId = null;
      state.activeTopicId = null;
      state.activePaperId = null;
      state.partialNotice = '';
      state.preservedNotice = '';
      closeModal();
      if (state.screen === 'workspace') {
        showScreen('wizard');
        writeHash('wizard');
      }
      state.step = 2;
      renderWizard();
      if (project.deletion_receipt) showReceiptModal('分析结果删除回执', project.deletion_receipt);
      toast('本次分析结果已删除；文献与方向保留，可重新分析。', 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function openDeleteWorkspaceModal() {
    showModal({
      title: '删除整个工作区',
      subtitle: '删除当前匿名工作区的全部项目与本地文件。',
      body: '<div class="notice bad"><strong>将删除：</strong>当前工作区的 ' + state.projects.length +
        ' 个项目，包括项目记录、全部 PDF 文件、逐页文本、证据、缺口、候选选题、论证卡与综述提纲。</div>' +
        '<div class="notice warn">删除后不可在应用内恢复；本地 MVP 不保留备份。工作区 token 会保留，但项目列表为空。' +
        '如果只想删除单个项目，请使用项目行的“删除”。</div>' +
        '<div class="notice info">已在其他浏览器复制的同一工作区链接，删除后也会看到空列表。</div>',
      footer: '<button class="btn ghost" data-action="close-modal">取消</button>' +
        '<button class="btn danger" data-action="confirm-delete-workspace">确认删除整个工作区</button>',
    });
  }

  async function confirmDeleteWorkspace() {
    try {
      const data = await api('/api/workspace', { method: 'DELETE' });
      state.projects = [];
      state.project = null;
      state.activeGapId = null;
      state.activeTopicId = null;
      state.pendingFiles = [];
      closeModal();
      showScreen('home');
      history.replaceState(null, '', location.pathname + location.search);
      renderHomeProjects();
      if (data && data.deletion_receipt) {
        showReceiptModal('工作区删除回执', data.deletion_receipt);
      }
      toast('工作区全部项目与本地文件已删除。', 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function openPrivacyModal() {
    showModal({
      title: '数据说明与本地边界',
      subtitle: 'PaperGap Research MVP · 匿名工作区',
      wide: true,
      body: [
        '<div class="notice info"><strong>只在本机处理。</strong> PDF、逐页文本、证据、缺口、选题与导出内容都保存在本机数据目录（默认 <span class="mono">mvp/data/</span>）；服务不向任何外部 LLM、统计服务或 CDN 发请求，也不产生 API 费用。</div>',
        '<div class="kv">',
        '<b>传输加密</b><span>默认 HTTPS，首次启动在本机生成自签名证书（含 localhost / 127.0.0.1），浏览器会提示证书不受信任；确认本机证书后才能继续。<span class="mono">--no-tls</span> 仅用于本机调试，不满足 PRD §6.4，不要通过不受信任网络使用。</span>',
        '<b>静态加密</b><span>SQLite 中的标题、作者、DOI、摘要、逐页文本、证据句、缺口/选题/论证/提纲文本以 AES-256-CBC + HMAC-SHA256 加密；上传 PDF 以 <span class="mono">.pdf.enc</span> 保存。schema、ID、时间、计数等非内容元数据仍为明文。</span>',
        '<b>密钥</b><span>密钥来自环境变量 <span class="mono">PAPERGAP_DATA_KEY</span> 或数据目录 <span class="mono">.pg_key</span>（权限 0600），只在本机；丢失密钥后已加密数据无法恢复。未实现密钥轮换，也未做云端托管或第三方备份。</span>',
        '<b>工作区</b><span>浏览器自动获得不可猜测的匿名 token；首页可复制含 token 的链接（放在 URL fragment 中，不进入查询串），在其他浏览器打开后恢复同一工作区。</span>',
        '<b>PDF 解析</b><span>通过 macOS 自带 PDFKit 的本地 Swift 组件逐页抽取文本；解析时使用 0600 临时文件并在完成后立即删除；未使用云端解析。</span>',
        '<b>规则引擎</b><span>线索句、主题、缺口、选题均为可解释规则与模板生成；不接入生成式模型，因此没有模型超时/限流/拒答路径。</span>',
        '<b>不做的事</b><span>不 OCR 扫描件、不抓取 DOI/arXiv、不做 Word/PDF 导出、不提供账号或团队协作；不解压上传文件，压缩炸弹不适用。</span>',
        '<b>四条删除路径</b><span>① 删除单篇文献；② 删除本次分析结果（保留文献与方向）；③ 删除单个项目；④ 删除整个工作区（全部项目、加密 PDF、逐页文本与派生结果）。每次删除返回计数回执，界面会显示范围。</span>',
        '<b>备份与第三方</b><span>本地 MVP 不保留备份，删除后应用内不可恢复；未接入第三方服务，无第三方日志需要删除。</span>',
        '<b>浏览器</b><span>支持桌面 Chrome/Edge/Safari/Firefox 最新两个大版本；版本较旧或缺少必要 Web API 时显示提示横幅，但不硬阻断可用功能。</span>',
        '<b>结果边界</b><span>规则引擎不判断文献质量，也不保证选题价值；所有结论需回到原文和导师评审。</span>',
        '</div>',
        '<div class="notice warn">请勿上传含敏感个人信息、未获授权的材料。删除不可在应用内撤销。</div>',
      ].join(''),
      footer: '<button class="btn primary" data-action="close-modal">知道了</button>',
    });
  }

  // ---------------------------------------------------------------------
  // Wizard
  // ---------------------------------------------------------------------
  const STEPS = [
    { n: 1, title: '方向设定', sub: '3 主 + 2 高级，均可跳过' },
    { n: 2, title: '上传文献', sub: 'PDF 逐页解析与校验' },
    { n: 3, title: '缺口筛选', sub: 'Top 5 + 待验证假设' },
    { n: 4, title: '选题与论证卡', sub: '1–2 个候选/缺口' },
  ];

  function staleBannerHtml() {
    const project = state.project;
    if (!project || project.status !== 'needs_reanalysis' || !hasAnalysis()) return '';
    const reason = project.stale_reason || '文献或方向已变更';
    return '<div class="notice warn stale-banner"><strong>结果待重算：</strong>' +
      esc(reason) + '。当前保留已有结果，可先核对；重新分析会重算证据/缺口，并尽量保留缺口备注、已编辑论证卡与有效提纲。</div>' +
      '<div class="empty-actions" style="justify-content:flex-start;margin-top:2px">' +
      '<button class="btn small primary" data-action="start-analysis" ' + (state.analyzing ? 'disabled' : '') + '>' +
      (state.analyzing ? '<span class="spinner"></span>正在重新分析…' : '重新分析') + '</button>' +
      '<button class="btn small" data-action="delete-analysis">删除本次分析结果</button>' +
      '<button class="btn small ghost" data-action="term" data-term="preserve">重算保留规则</button>' +
      '</div></div>';
  }

  function analysisNoticeHtml() {
    const parts = [];
    if (state.partialNotice) {
      parts.push('<div class="notice bad"><strong>部分结果：</strong>' + esc(state.partialNotice) +
        ' 已完成部分已保存，可重试分析。' +
        '<div class="empty-actions" style="justify-content:flex-start;margin-top:4px">' +
        '<button class="btn tiny" data-action="start-analysis">重试分析</button></div></div>');
    }
    if (state.preservedNotice) {
      parts.push('<div class="notice info"><strong>重算保留：</strong>' + esc(state.preservedNotice) + '</div>');
    }
    parts.push(analysisProgressHtml());
    return parts.join('');
  }

  function renderWizard() {
    if (!state.project) return;
    const project = state.project;
    $('#wizard-project').textContent = project.name;
    $('#wizard-state').textContent = statusLabel(project.status) + ' · ' +
      (project.papers || []).length + ' 篇文献';
    $('#wizard-steps').innerHTML = STEPS.map(step => {
      const cls = ['step'];
      if (state.step === step.n) cls.push('active');
      if (state.step > step.n) cls.push('done');
      return '<button class="' + cls.join(' ') + '" data-action="goto-step" data-step="' + step.n + '">' +
        '<span class="num">' + step.n + '</span>' +
        '<span><strong>' + step.title + '</strong><span>' + step.sub + '</span></span>' +
        '</button>';
    }).join('');
    $('#wizard-workspace-btn').classList.toggle('hidden', !hasAnalysis());
    $('#wizard-export-btn').classList.toggle('hidden', !hasAnalysis());
    const banner = $('#wizard-banner');
    if (banner) banner.innerHTML = staleBannerHtml() + analysisNoticeHtml();
    const panel = $('#wizard-panel');
    let inner;
    if (state.step === 1) inner = renderStepDirection();
    else if (state.step === 2) inner = renderStepUpload();
    else if (state.step === 3) inner = renderStepGaps();
    else inner = renderStepTopics();
    panel.innerHTML = inner;
    if (state.uploadBusy || state.analyzing || state.topicsBusy || state.argumentBusy) {
      setSaveStatus('saving', '处理中…');
    } else if (state.argumentDirty) {
      setSaveStatus('unsaved');
    } else {
      setSaveStatus('saved');
    }
    updateAnalysisProgressDom();
  }

  function setStep(step) {
    state.step = step;
    if (state.project) persistStep(state.project, step);
    window.scrollTo({ top: 0, behavior: 'instant' });
    renderWizard();
  }

  function renderStepDirection() {
    const d = (state.project && state.project.direction) || {};
    const advancedOpen = !!(d.method || d.time);
    return [
      '<div class="panel-head wizard-panel-head"><div>',
      '<h2>先说说你想研究什么</h2>',
      '<p>这 5 项都用于调整可行性/风险文案，不会被当作事实写进报告；不填也能继续。</p>',
      '</div></div>',
      '<div class="form-grid">',
      directionField('interest', '研究兴趣', '你关心的现象、任务或问题', d.interest, '例如：时序图学习在分布漂移下的鲁棒性', true),
      directionField('advisor', '导师方向', '课题组更熟悉的方法或领域', d.advisor, '例如：图表示学习、可靠机器学习', false),
      directionField('data', '数据 / 实验条件', '已有数据、算力或可申请的基准', d.data, '例如：公开时序图基准；实验室 4 张 GPU', true),
      '</div>',
      '<details class="advanced" ' + (advancedOpen ? 'open' : '') + '>',
      '<summary>高级设定（方法偏好、时间约束）</summary>',
      '<div class="form-grid advanced-grid">',
      directionField('method', '方法偏好', '更熟悉或更想采用的技术路线', d.method, '例如：对照实验、消融、跨数据集评测', false),
      directionField('time', '时间 / 篇幅', '开题、论文或项目的现实约束', d.time, '例如：8 周；中文毕业论文 1.5 万字', false),
      '</div></details>',
      '<div class="notice info"><strong>说明：</strong>方向只影响选题的可行性与风险提示；缺口与证据只来自你上传的文献原文。</div>',
      '<div class="footer-bar"><div class="left">',
      '<button class="btn ghost" data-action="skip-direction">跳过，直接上传文献</button>',
      '</div><div class="right">',
      '<button class="btn" data-action="save-direction">保存草稿</button>',
      '<button class="btn primary" data-action="next-upload">保存并继续：上传文献 →</button>',
      '</div></div>',
    ].join('');
  }

  function directionField(name, label, hint, value, placeholder, primary) {
    return [
      '<div class="field">',
      '<label for="dir-' + name + '">' + esc(label) + ' <span class="optional">' + (primary ? '主输入 · 可跳过' : '高级 · 可跳过') + '</span></label>',
      '<input class="input" id="dir-' + name + '" data-direction-field="' + name + '" maxlength="600" value="' + attr(value || '') + '" placeholder="' + attr(placeholder) + '">',
      '<div class="hint">' + esc(hint) + '</div>',
      '</div>',
    ].join('');
  }

  function formatBytes(value) {
    const bytes = Number(value) || 0;
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + 'KB';
    return (bytes / (1024 * 1024)).toFixed(1) + 'MB';
  }

  function paperMetaHtml(paper) {
    const bits = [];
    if (paper.authors) bits.push('作者：' + paper.authors);
    if (paper.year) bits.push(String(paper.year));
    if (paper.venue) bits.push(paper.venue);
    if (paper.doi) bits.push('DOI：' + paper.doi);
    if (!bits.length) return '';
    return '<div class="meta-line">' + bits.map(text =>
      '<span title="' + attr(text) + '">' + esc(text) + '</span>').join('') +
      '</div>' + (paper.abstract
        ? '<div class="paper-abstract" title="' + attr(paper.abstract) + '">摘要：' + esc(truncate(paper.abstract, 180)) + '</div>'
        : '');
  }

  function analysisStageLabel(stage) {
    return ({
      preparing: '准备分析',
      extracting: '逐页抽取证据',
      grouping: '归纳缺口',
      saving: '保存结果',
      done: '完成',
      error: '分析失败',
    })[stage] || stage || '分析中';
  }

  function analysisProgressHtml() {
    if (!state.analyzing && !(state.analysisStatus && state.analysisStatus.state === 'done')) return '';
    const status = state.analysisStatus || {};
    const pct = Math.max(0, Math.min(100, Number(status.progress) || 0));
    const eta = Number(status.eta_seconds) || 0;
    const processed = Number(status.processed_papers) || 0;
    const total = Number(status.total_papers) || 0;
    return '<div class="analysis-live" id="analysis-live">' +
      '<div class="row"><strong>' + (state.analyzing ? '<span class="spinner"></span>' : '') +
      esc(analysisStageLabel(status.stage)) + ' · ' + pct + '%</strong>' +
      '<span>' + processed + ' / ' + total + ' 篇' +
      (eta ? ' · 预计剩余约 ' + (eta >= 60 ? Math.ceil(eta / 60) + ' 分钟' : eta + ' 秒') : '') +
      '</span></div>' +
      '<div class="progress determinate"><i style="--p:' + pct + '%"></i></div>' +
      '<div class="row"><span>' + esc(status.message || '分析在本机同步执行；可轮询状态。') + '</span>' +
      '<span>硬超时 15 分钟，超时会保留已完成部分</span></div>' +
      '</div>';
  }

  function updateAnalysisProgressDom() {
    const existing = $('#analysis-live');
    if (!existing) return;
    if (!state.analyzing && !state.analysisStatus) {
      existing.remove();
      return;
    }
    const wrapper = document.createElement('div');
    wrapper.innerHTML = analysisProgressHtml();
    const next = wrapper.firstElementChild;
    if (next) existing.replaceWith(next);
  }

  function renderStepUpload() {
    const project = state.project;
    const papers = project.papers || [];
    const parsed = papers.filter(p => p.status === 'parsed');
    const metadata = papers.filter(p => p.source_type === 'metadata');
    const failures = papers.filter(p => p.status !== 'parsed' && p.source_type !== 'metadata');
    const uploadErrors = state.uploadErrors || [];
    const stats = project.stats || {};
    let rows = '';
    if (papers.length) {
      rows = '<div class="file-list">' + papers.map(paper => {
        const st = paperStatus(paper);
        const isMetadata = paper.source_type === 'metadata';
        return [
          '<div class="file-row">',
          '<div class="file-main">',
          '<span class="file-name">' + esc(paper.title || paper.filename) + '</span>',
          '<span class="file-meta"><span class="pill ' + st.cls + '">' + esc(st.label) + '</span>',
          isMetadata ? '<span class="source-badge">摘要级 / 未验证</span>' : '',
          paper.page_count ? '<span>' + paper.page_count + ' 页</span>' : '',
          !isMetadata && paper.filename && paper.filename !== paper.title
            ? '<span>' + esc(paper.filename) + '</span>' : '',
          '</span>',
          paperMetaHtml(paper),
          paper.error ? '<span class="file-error">' + esc(paper.error) + '</span>' : '',
          isMetadata ? '<span class="file-meta">仅题录/摘要，不产生证据，也不会进入正式缺口或选题。</span>' : '',
          '</div>',
          '<div class="file-actions">',
          '<button class="btn tiny" data-action="edit-metadata" data-id="' + attr(paper.id) + '">编辑元数据</button>',
          !isMetadata && paper.has_file
            ? '<button class="btn tiny ghost" data-action="open-pdf" data-paper="' + attr(paper.id) + '" data-page="1">打开 PDF</button>'
            : '',
          '<button class="btn tiny" data-action="remove-paper" data-id="' + attr(paper.id) + '" data-name="' + attr(paper.filename || paper.title) + '" data-status="' + attr(paper.status) + '">移除</button>',
          '</div></div>',
        ].join('');
      }).join('') + '</div>';
    } else {
      rows = '<div class="empty" style="margin-top:12px"><strong>还没有文献</strong><p>拖入或选择 3 篇以上文本层 PDF；少于 10 篇会提示证据可能不足，但可以继续。没有全文时也可以先粘贴题录（摘要级/未验证）。</p></div>';
    }
    const uploadErrorsHtml = uploadErrors.length ? (
      '<div class="notice bad"><strong>部分文件未保存或未解析：</strong><ul style="margin:5px 0 0 17px;padding:0">' +
      uploadErrors.map(e => {
        const canRetry = state.pendingFiles.some(file => file.name === e.filename);
        return '<li>' + esc(e.filename) + '：' + esc(e.message) +
          (canRetry ? ' <button class="btn tiny" data-action="retry-one-upload" data-name="' +
            attr(e.filename) + '">重试</button>' : '') + '</li>';
      }).join('') +
      '</ul></div>'
    ) : '';
    const pendingHtml = state.pendingFiles.length && !state.uploadBusy ? (
      '<div class="pending-files"><strong>有 ' + state.pendingFiles.length +
      ' 个文件未完成上传/解析（网络中断或校验失败）。</strong>' +
      '<ul>' + state.pendingFiles.map(file => '<li>' + esc(file.name) + '</li>').join('') + '</ul>' +
      '<div class="head-actions">' +
      '<button class="btn small primary" data-action="retry-upload">重试上传</button>' +
      '<button class="btn small ghost" data-action="clear-pending-upload">放弃这些文件</button>' +
      '</div><div class="tiny muted" style="margin-top:6px">不做分片续传；重试会重新上传整份文件。已成功解析的文献不会重复保存。</div></div>'
    ) : '';
    const failureHtml = failures.length ? (
      '<div class="notice warn"><strong>' + failures.length + ' 个文件未成功解析。</strong>失败文件会保留在清单中，可移除后换文本层 PDF；不会阻塞其他文献分析。</div>'
    ) : '';
    const lowCount = parsed.length > 0 && parsed.length < 10;
    const totalPages = Number(stats.total_pages) || 0;
    const totalSize = Number(stats.total_size_bytes) || 0;
    return [
      '<div class="panel-head wizard-panel-head"><div>',
      '<h2>导入文献</h2>',
      '<p>仅支持 .pdf；单文件 ≤50MB，每项目 ≤30 篇；项目总量 ≤300MB、≤1500 页。逐页抽取文本层；加密、损坏、扫描件、0 字节与非 PDF 会明确报错。</p>',
      '</div><div class="head-actions">',
      '<button class="btn small" data-action="add-metadata">粘贴题录（摘要级）</button>',
      '</div></div>',
      '<div class="dropzone" id="dropzone" data-action="choose-files" role="button" tabindex="0" aria-label="拖拽或选择 PDF">',
      '<strong>把 PDF 拖到这里，或点击选择</strong>',
      '<p>可一次选择多个文件；不支持 OCR，扫描件请先处理成可复制文本。不解压上传文件，压缩炸弹不适用。</p>',
      '<div class="drop-actions">',
      '<button class="btn primary" data-action="choose-files" type="button">选择 PDF</button>',
      '<button class="btn" data-action="add-metadata" type="button">粘贴题录</button>',
      '</div></div>',
      '<div class="upload-summary">',
      '<span class="pill">' + papers.length + ' / ' + MAX_PAPERS + ' 篇</span>',
      '<span class="pill ' + (parsed.length ? 'ok' : '') + '">' + parsed.length + ' 篇已解析</span>',
      metadata.length ? '<span class="pill warn">' + metadata.length + ' 条摘要级/未验证</span>' : '',
      failures.length ? '<span class="pill bad">' + failures.length + ' 篇异常</span>' : '',
      '</div>',
      '<div class="quota-line">',
      '<span class="pill ' + (totalPages > MAX_PROJECT_PAGES ? 'bad' : '') + '">项目页数 ' + totalPages + ' / ' + MAX_PROJECT_PAGES + ' 页</span>',
      '<span class="pill ' + (totalSize > MAX_PROJECT_BYTES ? 'bad' : '') + '">项目大小 ' + formatBytes(totalSize) + ' / 300MB</span>',
      '<button class="btn tiny ghost" data-action="term" data-term="quota">配额说明</button>',
      '</div>',
      state.uploadBusy ? '<div class="progress"><i></i></div><div class="progress-label"><span>正在上传并逐页解析 PDF…</span><span>本地处理，可保留文件清单重试</span></div>' : '',
      uploadErrorsHtml,
      pendingHtml,
      failureHtml,
      lowCount ? '<div class="notice warn">当前成功解析 ' + parsed.length + ' 篇，证据可能不足；建议 10–30 篇。仍可继续分析。</div>' : '',
      rows,
      '<div class="notice info"><strong>解析边界：</strong>MVP 使用 macOS PDFKit 抽取文本层，不会补齐缺失文字；如提示“无文本层”，请换文件。摘要级题录不产生正文证据。</div>',
      '<div class="footer-bar"><div class="left">',
      '<button class="btn" data-action="goto-step" data-step="1">← 上一步：方向</button>',
      '</div><div class="right">',
      '<button class="btn" data-action="goto-step" data-step="3"' + (!hasAnalysis() ? ' disabled title="先完成分析"' : '') + '>查看已有缺口</button>',
      '<button class="btn primary" data-action="start-analysis" ' + (state.analyzing || !parsed.length ? 'disabled' : '') + '>' +
      (state.analyzing ? '<span class="spinner"></span>正在分析…' : (hasAnalysis() ? '重新分析 →' : '开始分析 →')) + '</button>',
      '</div></div>',
    ].join('');
  }

  function renderStepGaps() {
    const project = state.project;
    const gaps = project.gaps || [];
    const formal = gaps.filter(g => g.formal);
    const hypotheses = gaps.filter(g => !g.formal);
    const selected = gaps.filter(g => g.selected);
    const stats = project.stats || {};
    if (!hasAnalysis()) {
      return [
        '<div class="panel-head wizard-panel-head"><div><h2>文献缺口</h2>',
        '<p>先上传文献并运行本地分析，系统才会展示有原文依据的缺口。</p></div></div>',
        '<div class="empty"><strong>还没有分析结果</strong>',
        '<p>没有解析成功的文献就无法抽取证据。系统不会生成 mock 缺口。</p>',
        '<div class="empty-actions"><button class="btn primary" data-action="goto-step" data-step="2">去上传文献 →</button></div></div>',
      ].join('');
    }
    if (!project.evidence.length) {
      return [
        '<div class="panel-head wizard-panel-head"><div><h2>没有抽到线索句</h2>',
        '<p>已解析 ' + (stats.parsed_paper_count || 0) + ' 篇文献，但没有匹配到 limitation、future work、lack、不足、缺乏等线索。</p></div></div>',
        '<div class="notice bad"><strong>本次不生成缺口。</strong>不会为了凑数伪造证据。你可以换用含更明确局限/未来工作段落的文献，或补充方向信息后重试。</div>',
        '<div class="footer-bar"><div class="left"><button class="btn" data-action="goto-step" data-step="1">修改方向</button></div>',
        '<div class="right"><button class="btn primary" data-action="goto-step" data-step="2">补充文献 →</button></div></div>',
      ].join('');
    }

    let filtered = formal.filter(g => {
      if (state.gapView === 'top' && !g.top5) return false;
      if (state.gapType !== '全部类型' && g.type !== state.gapType) return false;
      if (state.gapConf !== '全部置信度' && g.confidence !== state.gapConf) return false;
      return true;
    });
    const filterActive = state.gapType !== '全部类型' || state.gapConf !== '全部置信度';
    let formalHtml = filtered.map(g => gapCard(g, selected)).join('');
    if (!filtered.length) {
      formalHtml = '<div class="empty"><strong>当前筛选下没有正式缺口</strong><p>清空筛选，或补充文献后重新分析。</p><div class="empty-actions"><button class="btn" data-action="clear-gap-filters">清空筛选</button></div></div>';
    }
    const selectedIds = new Set(selected.map(g => g.id));
    const reachedLimit = selected.length >= MAX_SELECTED_GAPS;
    const hypothesisHtml = hypotheses.length ? [
      '<div class="hypotheses-wrap">',
      '<div class="section-label"><h3>待验证假设</h3><span class="pill warn">不进入 Top 5 · 证据不足</span></div>',
      '<div class="notice warn">这些主题只有单篇文献线索，或尚不足以形成跨文献共识；可用于下一步补文献，不能直接生成正式选题。</div>',
      hypotheses.map(g => gapCard(g, selected, true)).join(''),
      '</div>',
    ].join('') : '';
    const noFormal = !formal.length;
    const noFormalHtml = noFormal ? [
      '<div class="notice bad"><strong>暂未形成正式缺口。</strong>',
      '正式门槛是至少 2 篇独立文献或跨文献证据；当前只有待验证假设。系统不会凑数。建议补充同主题文献，或换一组更聚焦的文献。</div>',
    ].join('') : '';
    const allButton = formal.length > 5 ? (
      '<button class="chip ' + (state.gapView === 'all' ? 'active' : '') + '" data-action="gap-view" data-view="' + (state.gapView === 'all' ? 'top' : 'all') + '">' +
      (state.gapView === 'all' ? '收起，只看 Top 5' : '查看全部（' + formal.length + ' 条正式缺口）') + '</button>'
    ) : '';
    return [
      '<div class="panel-head wizard-panel-head"><div><h2>证据里的缺口</h2>',
      '<p>已从 ' + (stats.parsed_paper_count || 0) + ' 篇文献抽取 ' + project.evidence.length + ' 条线索；正式缺口按跨文献数、强度、置信度排序。</p></div></div>',
      '<div class="summary-strip">',
      summaryTile(project.evidence.length, '证据句'),
      summaryTile(formal.length, '正式缺口'),
      summaryTile(hypotheses.length, '待验证假设'),
      summaryTile(selected.length + ' / ' + MAX_SELECTED_GAPS, '已选缺口'),
      '</div>',
      noFormalHtml,
      noFormal ? '' : '<div class="gaps-head"><div><h3 style="font-size:14px">Top 5 正式缺口</h3><div class="tiny muted" style="margin-top:2px">勾选 1–3 条，生成每个缺口 1–2 个候选选题。</div></div>' + allButton + '</div>',
      noFormal ? '' : '<div class="filters"><span class="filter-label">类型</span>' +
        TYPE_OPTIONS.map(t => '<button class="chip ' + (state.gapType === t ? 'active' : '') + '" data-action="filter-type" data-value="' + attr(t) + '">' + esc(t) + '</button>').join('') +
        '</div><div class="filters"><span class="filter-label">置信度</span>' +
        CONF_OPTIONS.map(c => '<button class="chip ' + (state.gapConf === c ? 'active' : '') + '" data-action="filter-conf" data-value="' + attr(c) + '">' + esc(c) + '</button>').join('') +
        (filterActive ? '<button class="chip ghost" data-action="clear-gap-filters">清空筛选</button>' : '') +
        '</div>',
      noFormal ? '' : formalHtml,
      formal.length > 0 && formal.length < 5 ? '<div class="notice info">正式缺口不足 5 条，当前展示全部 ' + formal.length + ' 条；不凑数。</div>' : '',
      hypothesisHtml,
      '<div class="notice info"><strong>怎么判断的？</strong>点“为什么推荐”查看支撑文献、页码与原文。待验证假设不会被包装成正式结论。术语：' +
        '<button class="btn tiny ghost" data-action="term" data-term="gap_type">缺口类型</button>' +
        '<button class="btn tiny ghost" data-action="term" data-term="confidence">置信度</button>' +
        '<button class="btn tiny ghost" data-action="term" data-term="strength">证据强度</button>' +
        '<button class="btn tiny ghost" data-action="term" data-term="formal">正式/假设</button></div>',
      '<div class="footer-bar"><div class="left">',
      '<button class="btn" data-action="goto-step" data-step="2">← 上一步：文献</button>',
      '</div><div class="right">',
      '<span class="tiny muted">已选 ' + selected.length + ' / ' + MAX_SELECTED_GAPS + '</span>',
      '<button class="btn primary" data-action="generate-topics" ' + (state.topicsBusy || !selected.length ? 'disabled' : '') + '>' +
      (state.topicsBusy ? '<span class="spinner"></span>正在生成…' : '生成候选选题 →') + '</button>',
      '</div></div>',
    ].join('');
  }

  function summaryTile(value, label) {
    return '<div class="summary-tile"><b>' + esc(value) + '</b><span>' + esc(label) + '</span></div>';
  }

  function gapCard(g, selected, hypothesis) {
    const checked = !!g.selected;
    const maxReached = selected.length >= MAX_SELECTED_GAPS && !checked;
    const first = (g.evidence || [])[0];
    return [
      '<article class="gap-card ' + (checked ? 'selected ' : '') + (hypothesis ? 'hypothesis' : '') + '" data-gap-card="' + attr(g.id) + '">',
      '<div class="gap-top"><div style="min-width:0">',
      '<div class="gap-title">' + esc(g.title) + '</div>',
      '<div class="badges">',
      '<button class="badge type" data-action="term" data-term="gap_type" title="点击查看缺口类型解释">' + esc(g.type) + ' ?</button>',
      hypothesis
        ? '<button class="badge warn" data-action="term" data-term="formal" title="点击查看解释">待验证假设 ?</button>'
        : '<button class="badge formal" data-action="term" data-term="formal" title="点击查看解释">正式缺口 ?</button>',
      '<button class="badge conf" data-action="term" data-term="confidence">置信度 ' + esc(g.confidence) + ' ?</button>',
      '<button class="badge strength" data-action="term" data-term="strength">证据 ' + esc(g.strength) + ' ?</button>',
      '<span class="badge">' + (g.cross_papers || 0) + ' 篇独立文献</span>',
      '<span class="badge">' + (g.evidence_count || 0) + ' 条证据</span>',
      g.author_stated ? '<span class="badge warn">含作者自述</span>' : '',
      g.top5 ? '<span class="badge">Top ' + g.rank + '</span>' : '',
      '</div></div>',
      hypothesis ? '<span class="pill warn">不进 Top 5</span>' : (
        '<label class="select-box" title="' + (maxReached ? '最多选择 3 条' : '选择该缺口') + '">' +
        '<input type="checkbox" data-action="toggle-gap" data-id="' + attr(g.id) + '" ' +
        (checked ? 'checked ' : '') + (maxReached ? 'disabled ' : '') + '>已选</label>'
      ),
      '</div>',
      '<div class="tiny muted" style="margin-top:3px">判断依据：' + esc(g.rationale) + '</div>',
      first ? '<div class="evidence-preview"><div class="quote">“' + esc(shortQuote(first, 180)) + '”</div>' +
        '<div class="cite">' + esc(citation(first)) + (g.evidence_count > 1 ? ' · 另有 ' + (g.evidence_count - 1) + ' 条证据' : '') + '</div></div>' :
        '<div class="evidence-preview muted">没有可定位证据（系统不会伪造）。</div>',
      '<div class="gap-actions">',
      '<button class="btn tiny ghost" data-action="toggle-why" data-id="' + attr(g.id) + '">' + (state.openWhy.has(g.id) ? '收起判断依据' : '为什么推荐？') + '</button>',
      '<button class="btn tiny ghost" data-action="goto-workspace" data-gap="' + attr(g.id) + '" ' + (hasAnalysis() ? '' : 'disabled') + '>查看证据 →</button>',
      hypothesis ? '<span class="tiny muted">需补充同主题文献后才可能进入正式缺口</span>' : '',
      '</div>',
      '<div class="why ' + (state.openWhy.has(g.id) ? 'open' : '') + '">' + esc(g.why) + '</div>',
      '</article>',
    ].join('');
  }

  function renderStepTopics() {
    const project = state.project;
    const topics = project.topics || [];
    const selectedGaps = (project.gaps || []).filter(g => g.selected);
    if (!hasAnalysis()) {
      return [
        '<div class="panel-head wizard-panel-head"><div><h2>选题与论证卡</h2>',
        '<p>先上传并分析文献，再选择正式缺口生成选题。</p></div></div>',
        '<div class="empty"><strong>还没有分析结果</strong><p>系统不会凭空生成题目。</p>',
        '<div class="empty-actions"><button class="btn primary" data-action="goto-step" data-step="2">去上传文献 →</button></div></div>',
      ].join('');
    }
    if (!topics.length) {
      return [
        '<div class="panel-head wizard-panel-head"><div><h2>选题与论证卡</h2>',
        '<p>每个选中的正式缺口将生成 1–2 个候选选题；每个选题都引用缺口证据。</p></div></div>',
        '<div class="empty"><strong>还没有候选选题</strong>',
        '<p>' + (selectedGaps.length ? '已选 ' + selectedGaps.length + ' 条缺口，点击下方按钮生成。' : '请回到上一步，勾选 1–3 条正式缺口。') + '</p>',
        '<div class="empty-actions">',
        '<button class="btn" data-action="goto-step" data-step="3">' + (selectedGaps.length ? '重选缺口' : '去选择缺口') + '</button>',
        selectedGaps.length ? '<button class="btn primary" data-action="generate-topics" ' + (state.topicsBusy ? 'disabled' : '') + '>' + (state.topicsBusy ? '<span class="spinner"></span>生成中…' : '生成候选选题 →') + '</button>' : '',
        '</div></div>',
      ].join('');
    }
    const groups = [];
    topics.forEach(topic => {
      let group = groups.find(g => g.gapId === topic.gap_id);
      if (!group) {
        group = { gapId: topic.gap_id, topics: [] };
        groups.push(group);
      }
      group.topics.push(topic);
    });
    const groupHtml = groups.map(group => {
      const gap = (project.gaps || []).find(g => g.id === group.gapId);
      return [
        '<div class="topic-group">',
        '<div class="topic-group-head"><div>',
        '<h3 style="font-size:13px">' + esc(gap ? gap.title : '对应缺口') + '</h3>',
        '<div class="tiny muted">' + (gap ? esc(gap.type) + ' · ' + gap.cross_papers + ' 篇文献 · ' + gap.evidence_count + ' 条证据' : '') + '</div>',
        '</div><span class="pill">' + group.topics.length + ' 个候选</span></div>',
        '<div class="topic-grid">' + group.topics.map(topicCard).join('') + '</div>',
        '</div>',
      ].join('');
    }).join('');
    const arg = project.argument;
    const argHtml = arg ? argumentCard(arg, project) : [
      '<div class="arg-card"><div class="arg-card-head"><div><h3>论证卡</h3>',
      '<div class="small muted" style="margin-top:3px">选择一个候选选题后生成；可编辑、可导出。</div></div></div>',
      '<div class="empty"><strong>尚未选择选题</strong><p>点击任一候选选题下方的“选择并生成论证卡”。</p></div></div>',
    ].join('');
    return [
      '<div class="panel-head wizard-panel-head"><div><h2>把缺口变成可讨论的题目</h2>',
      '<p>每个缺口给出 1–2 个候选；先看证据、四维可行性与风险，再选一个生成可编辑的论证卡。最终报告只基于你选中的选题。</p></div></div>',
      project.outline && project.outline.stale ? '<div class="notice warn"><strong>提纲已过期：</strong>' + esc(project.outline.stale_reason || '论证卡已更新') + '。到证据工作台可重新生成；当前保留上次章节。</div>' : '',
      groupHtml,
      argHtml,
      '<div class="notice info"><strong>边界：</strong>题目来自规则模板，不是 LLM 生成；是否新颖、是否值得做，需要你和导师结合领域判断。</div>',
      '<div class="footer-bar"><div class="left">',
      '<button class="btn" data-action="goto-step" data-step="3">← 上一步：缺口</button>',
      '<button class="btn" data-action="goto-workspace" ' + (hasAnalysis() ? '' : 'disabled') + '>证据工作台</button>',
      '</div><div class="right">',
      '<button class="btn" data-action="open-export" data-kind="report" ' + (!arg ? 'disabled title="先生成论证卡"' : '') + '>导出最终报告 →</button>',
      '</div></div>',
    ].join('');
  }

  const FEASIBILITY_LABELS = {
    data: '数据', method: '方法', time: '时间', capability: '能力',
  };
  const RISK_LABELS = {
    technical: '技术', data: '数据', ethics: '伦理', time: '时间',
  };

  function matrixHtml(topic) {
    const feasibility = topic.feasibility_matrix || {};
    const risks = topic.risk_matrix || {};
    const feasibilityRows = Object.keys(FEASIBILITY_LABELS).map(key => {
      const item = feasibility[key] || {};
      return '<div class="matrix-row"><b>' + FEASIBILITY_LABELS[key] + '</b>' +
        '<span class="level ' + attr(item.level || 'medium') + '">' + levelLabel(item.level) + '</span>' +
        '<span class="matrix-note">' + esc(item.note || '—') + '</span></div>';
    }).join('');
    const riskRows = Object.keys(RISK_LABELS).map(key => {
      const item = risks[key] || {};
      const level = item.level || 'medium';
      return '<div class="matrix-row"><b>' + RISK_LABELS[key] + '</b>' +
        '<span class="level risk-' + attr(level) + '">' + riskLevelLabel(level) + '</span>' +
        '<span class="matrix-note">' + esc(item.note || '—') + '</span></div>';
    }).join('');
    return [
      '<div class="matrix">',
      '<div class="matrix-head"><span>可行性四维 · 综合 ' + esc(topic.feasibility_level || '—') +
      '</span><button class="term" data-action="term" data-term="feasibility">?</button></div>',
      feasibilityRows,
      '<div class="matrix-head" style="margin-top:7px"><span>风险四类 · 综合 ' + esc(topic.risk_level || '—') +
      '</span><button class="term" data-action="term" data-term="risk">?</button></div>',
      riskRows,
      '</div>',
    ].join('');
  }

  function topicCard(topic) {
    const selected = !!topic.selected;
    const evs = topic.evidence || [];
    return [
      '<article class="topic-card ' + (selected ? 'selected' : '') + '">',
      '<div class="topic-title">' + esc(topic.title) + '</div>',
      '<div class="tiny muted">对应缺口：' + esc(topic.gap_title || '') + '</div>',
      '<div class="topic-meta">',
      '<div><b>研究问题</b><span>' + esc(topic.question) + '</span></div>',
      '<div><b>方法</b><span>' + esc(topic.method) + '</span></div>',
      '<div><b>数据条件</b><span>' + esc(topic.data) + '</span></div>',
      '</div>',
      matrixHtml(topic),
      '<div class="tiny muted">' + (evs.length ? '引用证据：' + evs.slice(0, 3).map(ev => esc(citation(ev))).join('；') : esc('引用 ' + (topic.evidence_ids || []).length + ' 条证据')) + '</div>',
      '<div class="topic-foot">',
      '<span class="tiny muted">' + (selected ? '当前选中 · 已生成论证卡' : '规则模板 · 证据可追溯') + '</span>',
      '<button class="btn small ' + (selected ? '' : 'primary') + '" data-action="select-topic" data-id="' + attr(topic.id) + '" ' + (state.argumentBusy ? 'disabled' : '') + '>' +
      (state.argumentBusy && !selected ? '<span class="spinner"></span>' : '') + (selected ? '重新打开论证卡' : '选择并生成论证卡') + '</button>',
      '</div></article>',
    ].join('');
  }

  function argumentCard(arg, project) {
    const refs = arg.references || [];
    return [
      '<div class="arg-card">',
      '<div class="arg-card-head"><div><h3>论证卡</h3>',
      '<div class="small muted" style="margin-top:3px">' + esc(arg.topic_title || '') + '</div>',
      '<div class="tiny muted" style="margin-top:2px" id="arg-edited-meta">' + (arg.edited ? '用户已编辑 · ' + esc(formatDate(arg.edited_at || arg.updated_at)) : '规则引擎生成 · 生成于 ' + esc(arg.generated_at || '未记录')) + '</div>',
      '</div><span class="pill ' + (arg.edited ? 'warn' : 'ok') + '" id="arg-edited-badge">' + (arg.edited ? '已编辑' : '可编辑') + '</span></div>',
      '<div class="arg-grid">',
      argumentField('background', '背景', arg.background, true),
      argumentField('gap', '缺口', arg.gap, false),
      argumentField('question', '研究问题', arg.question, false),
      argumentField('method', '方法', arg.method, false),
      argumentField('data', '数据', arg.data, false),
      argumentField('contribution', '贡献', arg.contribution, false),
      argumentField('risk', '风险', arg.risk, true),
      argumentField('notes', '我的备注（可选）', arg.notes, false),
      '</div>',
      '<div class="arg-grid" style="margin-top:12px"><div class="full arg-refs"><strong>参考文献（来自上传文献）</strong>' +
      (refs.length ? '<ul>' + refs.map(ref => '<li>' + esc(ref.title || ref.filename) + ' · 第 ' + esc((ref.pages || []).join('、')) + ' 页 · ' + esc(ref.filename) + '</li>').join('') + '</ul>' : '<span class="muted">暂无参考文献。</span>') +
      '</div></div>',
      '<div class="arg-foot"><span class="tiny muted" id="arg-save-hint">' + (state.argumentDirty ? '有未保存修改' : '修改后自动保存，也可手动保存') + '</span>',
      '<span style="display:flex;gap:7px;flex-wrap:wrap">',
      '<button class="btn small" data-action="goto-workspace">在工作台核对证据</button>',
      '<button class="btn small primary" data-action="save-argument" ' + (state.argumentBusy ? 'disabled' : '') + '>' + (state.argumentBusy ? '<span class="spinner"></span>保存中…' : '保存论证卡') + '</button>',
      '</span></div>',
      '</div>',
    ].join('');
  }

  function argumentField(name, label, value, full) {
    return [
      '<div class="' + (full ? 'full' : '') + '">',
      '<label for="arg-' + name + '">' + esc(label) + '</label>',
      '<textarea class="textarea" id="arg-' + name + '" data-arg-field="' + name + '">' + esc(value || '') + '</textarea>',
      '</div>',
    ].join('');
  }

  function updateArgumentEditedBadge() {
    const arg = state.project && state.project.argument;
    if (!arg) return;
    const badge = $('#arg-edited-badge');
    if (badge) {
      badge.textContent = arg.edited ? '已编辑' : '可编辑';
      badge.className = 'pill ' + (arg.edited ? 'warn' : 'ok');
    }
    const meta = $('#arg-edited-meta');
    if (meta) {
      meta.textContent = arg.edited
        ? '用户已编辑 · ' + formatDate(arg.edited_at || arg.updated_at)
        : '规则引擎生成 · 生成于 ' + (arg.generated_at || '未记录');
    }
  }

  // ---------------------------------------------------------------------
  // Evidence workspace
  // ---------------------------------------------------------------------
  async function enterWorkspace() {
    if (!state.project) return;
    if (!hasAnalysis()) {
      toast('先完成文献分析，才能进入证据工作台。', 'error');
      state.step = 2;
      showScreen('wizard');
      writeHash('wizard');
      renderWizard();
      return;
    }
    state.activeGapId = state.activeGapId || firstGapId(state.project);
    state.wsDetailType = state.activeGapId ? 'gap' : 'gap';
    state.wsTab = 'gaps';
    showScreen('workspace');
    writeHash('workspace');
    renderWorkspace();
  }

  function renderWorkspace() {
    if (!state.project) return;
    const project = state.project;
    $('#ws-title').textContent = project.name;
    $('#ws-sub').textContent = '三栏复核：左侧当前缺口证据置顶；切换缺口同步；右侧核对原文、页码并定位 PDF。';
    $('#ws-paper-count').textContent = (project.papers || []).length + ' 篇 / ' + (project.evidence || []).length + ' 条证据';
    const banner = $('#workspace-banner');
    if (banner) banner.innerHTML = staleBannerHtml() + analysisNoticeHtml();
    const deleteAnalysis = $('#ws-delete-analysis');
    if (deleteAnalysis) deleteAnalysis.classList.toggle('hidden', !hasAnalysis());
    renderWorkspaceTabs();
    renderWorkspaceLeft();
    renderWorkspaceCenter();
    renderWorkspaceDetail();
    updateAnalysisProgressDom();
  }

  function renderWorkspaceTabs() {
    const tabs = [
      ['gaps', '缺口'],
      ['topics', '选题'],
      ['argument', '论证卡'],
      ['outline', '综述提纲'],
    ];
    $('#ws-tabs').innerHTML = tabs.map(t => (
      '<button class="tab ' + (state.wsTab === t[0] ? 'active' : '') + '" data-action="ws-tab" data-tab="' + t[0] + '">' + t[1] + '</button>'
    )).join('');
  }

  function renderWorkspaceLeft() {
    const project = state.project;
    const gap = currentGap();
    const box = $('#ws-papers');
    if (!gap) {
      box.innerHTML = '<div class="empty">还没有缺口。回到向导完成分析。</div>';
      return;
    }
    const gapEvidence = evidenceForGap(gap);
    const evidencePaperIds = Array.from(new Set(gapEvidence.map(e => e.paper_id)));
    const papers = project.papers || [];
    const evidencePapers = papers.filter(p => evidencePaperIds.indexOf(p.id) >= 0);
    const otherPapers = papers.filter(p => evidencePaperIds.indexOf(p.id) < 0);
    const evidenceByPaper = {};
    gapEvidence.forEach(ev => {
      if (!evidenceByPaper[ev.paper_id]) evidenceByPaper[ev.paper_id] = [];
      evidenceByPaper[ev.paper_id].push(ev);
    });
    const paperButton = (paper, isEvidence) => {
      const evs = evidenceByPaper[paper.id] || [];
      const pages = Array.from(new Set(evs.map(e => e.page_no)));
      const st = paperStatus(paper);
      return [
        '<button class="paper-item ' + (isEvidence ? 'evidence ' : '') + (state.activePaperId === paper.id ? 'active' : '') + '" data-action="ws-select-paper" data-id="' + attr(paper.id) + '">',
        '<div class="t">' + esc(paper.title || paper.filename) + '</div>',
        '<div class="m">',
        isEvidence ? '<span class="evidence-mark">证据</span>' : '<span class="pill ' + st.cls + '">' + esc(st.label) + '</span>',
        paper.source_type === 'metadata' ? '<span class="source-badge">摘要级/未验证</span>' : '',
        isEvidence ? '<span>第 ' + esc(pages.join('、')) + ' 页</span>' : '',
        paper.source_type !== 'metadata' ? '<span>全文 ' + (paper.page_count || 0) + ' 页</span>' : '',
        paper.year ? '<span>' + esc(paper.year) + '</span>' : '',
        '</div>',
        evs.length ? '<div class="ev-lines">“' + esc(shortQuote(evs[0], 80)) + '”' + (evs.length > 1 ? ' 等 ' + evs.length + ' 条' : '') + '</div>' : '',
        '</button>',
      ].join('');
    };
    box.innerHTML = [
      '<div class="evidence-summary"><strong>当前缺口证据（置顶）</strong>',
      '<p>' + esc(gap.title) + '</p>',
      '<p>' + evidencePapers.length + ' 篇文献 · ' + gapEvidence.length + ' 条证据 · 正式性：' + (gap.formal ? '正式缺口' : '待验证假设') + '</p>',
      '</div>',
      evidencePapers.length ? evidencePapers.map(p => paperButton(p, true)).join('') : '<div class="empty">该缺口没有可定位证据。</div>',
      '<div class="paper-group-label" style="margin-top:12px">其他文献</div>',
      otherPapers.length ? otherPapers.map(p => paperButton(p, false)).join('') : '<div class="tiny muted">没有其他文献。</div>',
    ].join('');
  }

  function renderWorkspaceCenter() {
    const project = state.project;
    const box = $('#ws-center');
    const gaps = project.gaps || [];
    if (!gaps.length) {
      box.innerHTML = '<div class="empty"><strong>没有缺口</strong><p>回到向导补充文献并分析。</p></div>';
      return;
    }
    if (state.wsTab === 'gaps') {
      box.innerHTML = [
        '<div class="center-section-head"><div><h3>缺口清单</h3><p>点击缺口，左侧自动置顶其证据文献；右侧显示判断依据。</p></div>',
        '<span class="pill">' + gaps.filter(g => g.formal).length + ' 正式 · ' + gaps.filter(g => !g.formal).length + ' 假设</span></div>',
        gaps.map(g => [
          '<button class="ws-gap-card ' + (state.activeGapId === g.id ? 'active' : '') + '" data-action="ws-select-gap" data-id="' + attr(g.id) + '">',
          '<div class="t">' + esc(g.title) + '</div>',
          '<div class="m">',
          '<span class="badge type">' + esc(g.type) + '</span>',
          g.formal ? '<span class="badge formal">正式</span>' : '<span class="badge warn">假设</span>',
          '<span class="badge conf">置信度 ' + esc(g.confidence) + '</span>',
          '<span class="badge">' + g.cross_papers + ' 篇 · ' + g.evidence_count + ' 条证据</span>',
          '</div></button>',
        ].join('')).join(''),
      ].join('');
      return;
    }
    if (state.wsTab === 'topics') {
      const topics = project.topics || [];
      if (!topics.length) {
        box.innerHTML = '<div class="empty"><strong>还没有候选选题</strong><p>回到向导第 3 步勾选正式缺口，再生成选题。</p><div class="empty-actions"><button class="btn" data-action="goto-step" data-step="3">去选择缺口</button></div></div>';
        return;
      }
      box.innerHTML = [
        '<div class="center-section-head"><div><h3>候选选题</h3><p>点击选题查看方法、数据、可行性和风险；生成论证卡在向导第 4 步。</p></div></div>',
        topics.map(t => [
          '<button class="ws-topic-card ' + (state.activeTopicId === t.id ? 'active' : '') + '" data-action="ws-select-topic" data-id="' + attr(t.id) + '">',
          '<div class="t">' + esc(t.title) + '</div>',
          '<div class="q">' + esc(t.question) + '</div>',
          '<div class="m"><span class="badge">' + esc(t.gap_title || '') + '</span><span class="badge">可行性 ' + esc(t.feasibility_level || '中') + '</span><span class="badge">风险 ' + esc(t.risk_level || '中') + '</span></div>',
          '</button>',
        ].join('')).join(''),
      ].join('');
      return;
    }
    if (state.wsTab === 'argument') {
      const arg = project.argument;
      if (!arg) {
        box.innerHTML = '<div class="empty"><strong>还没有论证卡</strong><p>在向导第 4 步选择一个候选选题生成。</p><div class="empty-actions"><button class="btn" data-action="goto-step" data-step="4">去选题</button></div></div>';
        return;
      }
      box.innerHTML = [
        '<div class="center-section-head"><div><h3>' + esc(arg.topic_title || '论证卡') + '</h3>',
        '<p>' + (arg.edited ? '用户已编辑 · ' + esc(formatDate(arg.edited_at || arg.updated_at)) : '规则生成 · 生成于 ' + esc(arg.generated_at || '未记录')) + '</p></div>',
        '<button class="btn small" data-action="edit-argument">去编辑</button></div>',
        '<div class="detail-section"><h4>背景</h4><p>' + esc(arg.background) + '</p></div>',
        '<div class="detail-section"><h4>缺口</h4><p>' + esc(arg.gap) + '</p></div>',
        '<div class="detail-section"><h4>研究问题</h4><p>' + esc(arg.question) + '</p></div>',
        '<div class="detail-section"><h4>方法 / 数据</h4><p>' + esc(arg.method) + '</p><p>' + esc(arg.data) + '</p></div>',
        '<div class="detail-section"><h4>贡献</h4><p>' + esc(arg.contribution) + '</p></div>',
        '<div class="detail-section"><h4>风险</h4><p>' + esc(arg.risk) + '</p></div>',
        arg.notes ? '<div class="detail-section"><h4>我的备注</h4><p>' + esc(arg.notes) + '</p></div>' : '',
      ].join('');
      return;
    }
    // outline
    const outline = project.outline;
    if (!outline || !outline.sections || !outline.sections.length) {
      box.innerHTML = [
        '<div class="empty"><strong>还没有综述提纲</strong>',
        '<p>基于当前缺口/选题生成章节、每节论点与可用证据；不生成综述初稿。</p>',
        '<div class="empty-actions"><button class="btn primary" data-action="generate-outline" ' + (state.outlineBusy ? 'disabled' : '') + '>' + (state.outlineBusy ? '<span class="spinner"></span>生成中…' : '生成综述提纲') + '</button></div></div>',
      ].join('');
      return;
    }
    const outlineButtons = [
      '<button class="btn small" data-action="save-outline" ' + (state.outlineBusy ? 'disabled' : '') + '>保存提纲</button>',
      '<button class="btn small" data-action="open-export" data-kind="outline">导出/复制 Markdown</button>',
      '<button class="btn small" data-action="generate-outline" ' + (state.outlineBusy ? 'disabled' : '') + '>' + (state.outlineBusy ? '重新生成中…' : '重新生成') + '</button>',
    ].join('');
    box.innerHTML = [
      '<div class="center-section-head"><div><h3>综述提纲（基础版）</h3><p>章节 + 论点 + 可用证据；可编辑、保存、导出；不生成初稿。</p></div>',
      '<span style="display:flex;gap:6px;flex-wrap:wrap">' + outlineButtons + '</span></div>',
      outline.stale
        ? '<div class="notice warn"><strong>提纲已过期：</strong>' + esc(outline.stale_reason || '论证卡已更新') + '。可点击“重新生成”；当前保留上次章节，导出时会带过期提示。</div>'
        : '',
      (outline.sections || []).map((section, index) => [
        '<div class="outline-section" data-outline-section data-index="' + index + '" data-evidence-ids="' + attr(JSON.stringify(section.evidence_ids || [])) + '">',
        '<label class="tiny muted" for="outline-title-' + index + '">章节标题</label>',
        '<input class="input" id="outline-title-' + index + '" data-outline-field="title" data-index="' + index + '" maxlength="200" value="' + attr(section.title || '') + '">',
        '<label class="tiny muted" for="outline-claim-' + index + '" style="display:block;margin-top:6px">本节论点</label>',
        '<textarea class="textarea" id="outline-claim-' + index + '" data-outline-field="claim" data-index="' + index + '" maxlength="4000">' + esc(section.claim || '') + '</textarea>',
        '<div class="ev">可用证据：' + ((section.evidence || []).length ? (section.evidence || []).map(e => esc(citation(e))).join('；') : '暂无') + '</div>',
        '</div>',
      ].join('')).join(''),
      state.outlineDirty ? '<div class="tiny muted" id="outline-save-hint">有未保存的提纲修改，点击“保存提纲”后生效。</div>' : '',
      '<div class="notice info">提纲仅提供结构与证据位置，不替写正文。</div>',
    ].join('');
  }

  function renderWorkspaceDetail() {
    const project = state.project;
    const box = $('#ws-detail');
    const paper = state.activePaperId ? (project.papers || []).find(p => p.id === state.activePaperId) : null;
    const gap = currentGap();
    const topic = currentTopic();
    if (state.wsDetailType === 'paper' && paper) {
      const evs = evidenceByPaper(paper.id);
      const st = paperStatus(paper);
      const metaBits = [
        paper.authors ? '作者：' + paper.authors : '',
        paper.year ? String(paper.year) : '',
        paper.venue || '',
        paper.doi ? 'DOI：' + paper.doi : '',
      ].filter(Boolean);
      box.innerHTML = [
        '<div class="detail-title">' + esc(paper.title || paper.filename) + '</div>',
        '<div class="detail-sub">' + esc(paper.filename || '题录') + ' · ' +
          (paper.source_type === 'metadata' ? '摘要级/未验证' : (paper.page_count || 0) + ' 页') +
          ' · <span class="pill ' + st.cls + '">' + esc(st.label) + '</span></div>',
        paper.source_type === 'metadata'
          ? '<div class="notice warn">该条目只有题录/摘要，没有正文，不产生证据，也不能进入正式缺口或选题。</div>'
          : '',
        metaBits.length ? '<div class="detail-section"><h4>元数据</h4><p>' + metaBits.map(esc).join(' · ') + '</p></div>' : '',
        paper.abstract ? '<div class="detail-section"><h4>摘要</h4><p>' + esc(paper.abstract) + '</p></div>' : '',
        paper.error ? '<div class="notice warn">' + esc(paper.error) + '</div>' : '',
        '<div class="head-actions" style="margin-bottom:8px">' +
          '<button class="btn small" data-action="edit-metadata" data-id="' + attr(paper.id) + '">编辑元数据</button>' +
          (paper.has_file ? '<button class="btn small ghost" data-action="open-pdf" data-paper="' + attr(paper.id) + '" data-page="1">打开 PDF</button>' : '') +
        '</div>',
        '<div class="detail-section"><h4>该文献在当前项目中的线索</h4>',
        evs.length ? evs.map(ev => evidenceBlock(ev)).join('') : '<p class="muted">该文献未被抽取为证据；可能没有明确线索，或解析失败。</p>',
        '</div>',
      ].join('');
      return;
    }
    if (state.wsDetailType === 'topic' && topic) {
      const gapForTopic = (project.gaps || []).find(g => g.id === topic.gap_id);
      box.innerHTML = [
        '<div class="detail-title">' + esc(topic.title) + '</div>',
        '<div class="detail-sub">' + esc(gapForTopic ? gapForTopic.title : '') + '</div>',
        '<div class="detail-section"><h4>研究问题</h4><p>' + esc(topic.question) + '</p></div>',
        '<div class="detail-section"><h4>方法</h4><p>' + esc(topic.method) + '</p></div>',
        '<div class="detail-section"><h4>数据</h4><p>' + esc(topic.data) + '</p></div>',
        '<div class="detail-section"><h4>可行性 / 风险矩阵</h4>' + matrixHtml(topic) + '</div>',
        '<div class="detail-section"><h4>完整说明</h4><p>' + esc(topic.feasibility) + '</p><p>' + esc(topic.risk) + '</p></div>',
        '<div class="detail-section"><h4>引用证据</h4>' + ((topic.evidence || []).length ? topic.evidence.map(ev => evidenceBlock(ev)).join('') : '<p class="muted">无。</p>') + '</div>',
      ].join('');
      return;
    }
    if (!gap) {
      box.innerHTML = '<div class="empty"><strong>选择缺口或文献</strong><p>左侧文献和中间缺口都可以点选，这里会显示证据原文、页码与判断依据。</p></div>';
      return;
    }
    box.innerHTML = [
      '<div class="detail-title">' + esc(gap.title) + '</div>',
      '<div class="detail-sub">' + (gap.formal ? '正式缺口' : '待验证假设') + ' · ' + esc(gap.type) + '</div>',
      '<div class="badges">' +
      '<button class="badge conf" data-action="term" data-term="confidence">置信度 ' + esc(gap.confidence) + ' ?</button>' +
      '<button class="badge strength" data-action="term" data-term="strength">证据强度 ' + esc(gap.strength) + ' ?</button>' +
      '<span class="badge">' + gap.cross_papers + ' 篇独立文献</span>' +
      (gap.author_stated ? '<span class="badge warn">含作者自述</span>' : '') +
      '<button class="badge" data-action="term" data-term="formal">' + (gap.formal ? '跨文献证据' : '单篇待验证') + ' ?</button></div>',
      '<div class="detail-section"><h4>判断依据</h4><p>' + esc(gap.rationale) + '</p></div>',
      '<div class="detail-section"><h4>为什么推荐 / 为什么不进正式</h4><p>' + esc(gap.why) + '</p></div>',
      '<div class="detail-section"><h4>可能研究方向</h4><p>' + esc(gap.possible_direction) + '</p></div>',
      '<div class="detail-section">',
      '<h4>我的备注</h4>',
      '<textarea class="textarea" id="gap-note" maxlength="1000" placeholder="给这条缺口写备注，例如：重点跟进、需要补充的基准…" style="min-height:64px;font-size:12px">' + esc(gap.user_note || '') + '</textarea>',
      '<div style="display:flex;align-items:center;gap:8px;margin-top:6px;flex-wrap:wrap">',
      '<button class="btn small" data-action="save-gap-note" data-id="' + attr(gap.id) + '">保存备注</button>',
      '<span class="tiny muted" id="gap-note-hint">备注仅保存在本机；留空保存可清除。</span>',
      '</div>',
      '</div>',
      '<div class="detail-section"><h4>证据原文（' + (gap.evidence || []).length + '）</h4>' + ((gap.evidence || []).length ? gap.evidence.map(ev => evidenceBlock(ev)).join('') : '<p class="muted">无。</p>') + '</div>',
      '<button class="btn small" data-action="open-export" data-kind="audit">导出审计包</button>',
    ].join('');
  }

  function evidenceBlock(ev) {
    const paper = ((state.project && state.project.papers) || []).find(p => p.id === ev.paper_id);
    const hasFile = !!(paper && paper.has_file);
    return [
      '<div class="evidence-block" data-evidence-id="' + attr(ev.id) + '">',
      '<div class="m"><span class="pill">' + esc(citation(ev)) + '</span><span class="badge">' + esc(ev.gap_type) + '</span><span class="badge">' + esc(ev.strength) + '</span><span class="badge">线索：' + esc(ev.cue) + '</span></div>',
      '<div class="q">“' + esc(ev.sentence) + '”</div>',
      '<div class="m"><span>关键词：' + esc((ev.keywords || []).join('、') || ev.keyword || '—') +
        (ev.locatable ? '' : '<span class="badge warn">定位需人工核对</span>') + '</span></div>',
      '<div class="gap-actions">',
      '<button class="btn tiny" data-action="locate-evidence" data-id="' + attr(ev.id) + '">定位原文</button>',
      (hasFile && ev.page_no)
        ? '<button class="btn tiny ghost" data-action="open-pdf" data-paper="' + attr(ev.paper_id) +
          '" data-page="' + esc(ev.page_no) + '">打开 PDF 第 ' + esc(ev.page_no) + ' 页</button>'
        : '<span class="tiny muted">没有可打开的 PDF 文件</span>',
      '</div>',
      '</div>',
    ].join('');
  }

  function escapeRegExp(value) {
    return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  function highlightPageText(text, ev) {
    const pageText = String(text || '');
    let start = Number.isInteger(ev.char_start) ? ev.char_start : null;
    let end = Number.isInteger(ev.char_end) ? ev.char_end : null;
    let method = '保存的字符偏移';
    if (start === null || end === null || start < 0 || end > pageText.length ||
        pageText.slice(start, end) !== ev.sentence) {
      start = pageText.indexOf(ev.sentence);
      end = start >= 0 ? start + ev.sentence.length : null;
      method = '原文精确匹配';
    }
    if (start === null || start < 0) {
      try {
        const pattern = String(ev.sentence || '').split(/\s+/).filter(Boolean)
          .map(escapeRegExp).join('\\s+');
        const match = pattern ? pageText.match(new RegExp(pattern)) : null;
        if (match && match.index !== undefined) {
          start = match.index;
          end = match.index + match[0].length;
          method = '空白归一化匹配';
        }
      } catch (e) { /* ignore */ }
    }
    if (start === null || start < 0 || end === null) {
      return { html: esc(pageText), marked: false, method: '' };
    }
    return {
      html: esc(pageText.slice(0, start)) +
        '<mark>' + esc(pageText.slice(start, end)) + '</mark>' +
        esc(pageText.slice(end)),
      marked: true,
      method: method,
    };
  }

  async function locateEvidence(evId) {
    if (!state.project) return;
    const ev = (state.project.evidence || []).find(item => item.id === evId);
    if (!ev) { toast('证据不存在，请刷新后重试。', 'error'); return; }
    if (!ev.page_no) {
      showModal({
        title: '无法定位原文',
        body: '<div class="notice bad"><strong>原因：</strong>' +
          esc(ev.locatable_reason || '该证据没有页码，无法定位到 PDF。') + '</div>',
        footer: '<button class="btn primary" data-action="close-modal">知道了</button>',
      });
      return;
    }
    const requestId = ++state.locateRequest;
    showModal({
      title: '正在读取第 ' + ev.page_no + ' 页原文…',
      body: '<div class="loading-block"><span class="spinner"></span>从本地逐页文本读取…</div>',
      footer: '<button class="btn ghost" data-action="close-modal">关闭</button>',
    });
    let pageText = '';
    let loadError = '';
    try {
      const data = await api('/api/projects/' + encodeURIComponent(state.project.id) +
        '/papers/' + encodeURIComponent(ev.paper_id) + '/pages/' + ev.page_no);
      pageText = data.text || '';
    } catch (e) {
      loadError = e.message || '读取该页文本失败。';
    }
    if (requestId !== state.locateRequest) return;
    const paper = (state.project.papers || []).find(p => p.id === ev.paper_id);
    const hasFile = !!(paper && paper.has_file);
    const highlighted = pageText ? highlightPageText(pageText, ev) : { html: '', marked: false };
    const reason = ev.locatable ? '' : (ev.locatable_reason || '该句未能在该页原文中精确定位。');
    const footer = '<button class="btn ghost" data-action="close-modal">关闭</button>' +
      (hasFile
        ? '<button class="btn primary" data-action="open-pdf" data-paper="' + attr(ev.paper_id) +
          '" data-page="' + esc(ev.page_no) + '">打开 PDF 第 ' + esc(ev.page_no) + ' 页</button>'
        : '<button class="btn" disabled title="该文献没有 PDF 文件">没有可打开的 PDF</button>');
    if (loadError) {
      showModal({
        title: '无法定位原文',
        subtitle: citation(ev),
        body: '<div class="notice bad"><strong>原因：</strong>' + esc(loadError) + '</div>',
        footer: footer,
      });
      return;
    }
    showModal({
      title: '定位原文 · ' + citation(ev),
      subtitle: '第 ' + ev.page_no + ' 页 / 共 ' + (paper ? paper.page_count : '—') + ' 页；字符范围 ' +
        (ev.char_start == null ? '未记录' : ev.char_start + '–' + ev.char_end) +
        '；quote_hash ' + esc((ev.quote_hash || '').slice(0, 12) || '未记录'),
      wide: true,
      body: [
        '<div class="locate-meta">' +
          '<span class="badge type">' + esc(ev.gap_type) + '</span>' +
          '<span class="badge conf">证据强度 ' + esc(ev.strength) + '</span>' +
          '<span class="badge ' + (ev.locatable ? 'formal' : 'warn') + '">' +
            (ev.locatable ? '可定位' : '定位需人工核对') + '</span>' +
          (highlighted.marked ? '<span class="badge">高亮方式：' + esc(highlighted.method) + '</span>' : '') +
        '</div>',
        (reason
          ? '<div class="notice warn"><strong>定位说明：</strong>' + esc(reason) +
            ' 下面展示整页原文，请人工核对，不伪造位置。</div>'
          : ''),
        '<div class="locate-body">' + highlighted.html + '</div>',
        '<div class="notice info">高亮片段来自本机保存的逐页文本；“打开 PDF”使用浏览器内置查看器并跳到对应页，不依赖外部 PDF.js/CDN。</div>',
      ].join(''),
      footer: footer,
    });
  }

  function openEvidencePdf(paperId, page) {
    if (!state.project) return;
    const paper = (state.project.papers || []).find(p => p.id === paperId);
    if (!paper) { toast('文献不存在。', 'error'); return; }
    if (!paper.has_file) {
      toast('该文献为摘要级题录或解析失败文件，没有可打开的 PDF。', 'error');
      return;
    }
    const pageNo = Number(page) || 1;
    const url = '/api/projects/' + encodeURIComponent(state.project.id) +
      '/papers/' + encodeURIComponent(paperId) + '/file#page=' + pageNo;
    const win = window.open(url, '_blank');
    if (win) {
      try { win.opener = null; } catch (e) { /* ignore */ }
    } else {
      toast('浏览器拦截了新窗口；请允许弹出窗口后重试。', 'error');
    }
  }

  function showGlossary(key) {
    const term = GLOSSARY[key];
    if (!term) return;
    const existing = document.getElementById('glossary-overlay');
    if (existing) existing.remove();
    const overlay = document.createElement('div');
    overlay.id = 'glossary-overlay';
    overlay.className = 'modal-overlay';
    overlay.innerHTML = '<div class="modal" role="dialog" aria-modal="true">' +
      '<div class="modal-head"><div><h3>' + esc(term.title) + '</h3>' +
      '<p>中文为主，保留英文术语；点击遮罩或关闭返回。</p></div>' +
      '<button class="modal-close" data-close-glossary aria-label="关闭">×</button></div>' +
      '<div class="modal-body"><p class="small" style="line-height:1.7;color:#374151">' +
      esc(term.body) + '</p></div>' +
      '<div class="modal-foot"><button class="btn primary" data-close-glossary>知道了</button></div>' +
      '</div>';
    document.body.appendChild(overlay);
    overlay.addEventListener('click', event => {
      if (event.target === overlay || event.target.closest('[data-close-glossary]')) {
        overlay.remove();
      }
    });
  }

  const TOUR_STEPS = [
    {
      title: '第 1 步：先设定方向',
      body: '研究兴趣、导师方向、数据条件都可以跳过；它们只影响可行性/风险提示，不会写进证据。',
      list: ['修改方向且已有结果时，顶部会提示“结果待重算”。', '自动保存；不需要手动提交。'],
    },
    {
      title: '第 2 步：上传 PDF 或粘贴题录',
      body: '文本层 PDF 会逐页抽取证据；题录只有摘要，标“摘要级/未验证”，不进入正式证据。',
      list: ['单文件 ≤50MB；项目 ≤300MB、≤1500 页、≤30 篇。', '精确重复自动合并；标题相似会弹窗让你选择合并/保留。', '失败文件可重试或移除，不会阻塞其他文献。'],
    },
    {
      title: '第 3 步：核对缺口与术语',
      body: '正式缺口至少 2 篇独立文献；单篇线索只进“待验证假设”。点徽标上的“?”可看术语解释。',
      list: ['Top 5 只是排序，不是价值判断。', '证据强度、置信度、缺口类型都有可点击说明。'],
    },
    {
      title: '第 4 步：选题、可行性与风险',
      body: '每个正式缺口生成 1–2 个候选；四维可行性取最低维度，风险取最高类别。',
      list: ['选择候选后生成可编辑论证卡。', '重新分析默认保留缺口备注、已编辑论证卡与有效提纲。'],
    },
    {
      title: '证据工作台与导出',
      body: '左侧置顶当前缺口证据；右侧可“定位原文”高亮或打开 PDF 对应页。',
      list: ['导出 Markdown 报告/证据表/审计包/提纲。', '删除分析结果、单篇文献、项目或整个工作区都会显示计数回执。'],
    },
  ];

  function maybeStartTour() {
    let seen = false;
    try { seen = localStorage.getItem(TOUR_KEY) === '1'; } catch (e) { /* ignore */ }
    if (seen || !state.project) return;
    setTimeout(() => { if (state.project && state.tourStep === 0) startTour(); }, 450);
  }

  function startTour() {
    if (!state.project) { toast('先打开或新建一个项目，再查看新手引导。', 'error'); return; }
    state.tourStep = 1;
    renderTour();
  }

  function renderTour() {
    const root = $('#tour-root');
    if (!root) return;
    if (!state.tourStep) { root.innerHTML = ''; return; }
    const index = Math.min(Math.max(state.tourStep, 1), TOUR_STEPS.length) - 1;
    const step = TOUR_STEPS[index];
    const dots = TOUR_STEPS.map((_, i) =>
      '<i class="' + (i === index ? 'on' : '') + '"></i>').join('');
    root.innerHTML = '<div class="tour-card" role="dialog" aria-label="新手引导">' +
      '<div class="tour-kicker">新手引导 · ' + (index + 1) + ' / ' + TOUR_STEPS.length + '</div>' +
      '<h3>' + esc(step.title) + '</h3>' +
      '<p>' + esc(step.body) + '</p>' +
      '<ul>' + step.list.map(item => '<li>' + esc(item) + '</li>').join('') + '</ul>' +
      '<div class="tour-actions">' +
      '<div class="tour-dots">' + dots + '</div>' +
      '<div class="right">' +
      '<button class="btn tiny ghost" data-action="tour-skip">跳过</button>' +
      (index > 0 ? '<button class="btn tiny" data-action="tour-prev">上一步</button>' : '') +
      '<button class="btn tiny primary" data-action="' + (index === TOUR_STEPS.length - 1 ? 'tour-done' : 'tour-next') + '">' +
      (index === TOUR_STEPS.length - 1 ? '完成' : '下一步') + '</button>' +
      '</div></div></div>';
  }

  function closeTour() {
    state.tourStep = 0;
    try { localStorage.setItem(TOUR_KEY, '1'); } catch (e) { /* ignore */ }
    const root = $('#tour-root');
    if (root) root.innerHTML = '';
  }

  function detectBrowserSupport() {
    const banner = $('#browser-banner');
    if (!banner) return;
    const ua = navigator.userAgent || '';
    let name = '';
    let version = 0;
    let match = ua.match(/Edg\/(\d+)/);
    if (match) { name = 'Edge'; version = Number(match[1]); }
    if (!name) {
      match = ua.match(/Chrome\/(\d+)/);
      if (match && !/OPR\//.test(ua)) { name = 'Chrome'; version = Number(match[1]); }
    }
    if (!name) {
      match = ua.match(/Firefox\/(\d+)/);
      if (match) { name = 'Firefox'; version = Number(match[1]); }
    }
    if (!name) {
      match = ua.match(/Version\/(\d+).*Safari/);
      if (match) { name = 'Safari'; version = Number(match[1]); }
    }
    const minimum = { Chrome: 156, Edge: 156, Firefox: 144, Safari: 17 };
    const missing = [];
    if (!window.fetch) missing.push('fetch');
    if (!window.FormData) missing.push('FormData');
    if (!window.Promise) missing.push('Promise');
    if (!window.URLSearchParams) missing.push('URLSearchParams');
    let message = '';
    if (missing.length) {
      message = '当前浏览器缺少必要 Web API（' + missing.join('、') +
        '），部分功能可能不可用。建议使用最新版桌面 Chrome/Edge/Safari/Firefox。';
    } else if (!name) {
      message = '未能识别当前浏览器。本工具支持桌面 Chrome/Edge/Safari/Firefox 最新两个大版本；' +
        '当前界面可用，但兼容性未验证。';
    } else if (version < minimum[name]) {
      message = '当前 ' + name + ' ' + version + ' 版本较旧。建议升级到最新两个大版本；' +
        '当前不会被硬阻断，但部分交互可能异常。';
    }
    if (!message) { banner.classList.add('hidden'); return; }
    banner.classList.remove('hidden');
    banner.innerHTML = '<span><strong>浏览器兼容提示：</strong>' + esc(message) + '</span>' +
      '<button data-action="dismiss-browser-banner" aria-label="关闭提示">×</button>';
  }

  // ---------------------------------------------------------------------
  // Events
  // ---------------------------------------------------------------------
  function handleClick(e) {
    const input = e.target.closest('input');
    if (input && input.dataset.action === 'toggle-gap') return;
    const target = e.target.closest('[data-action]');
    if (!target) return;
    const action = target.dataset.action;
    if (action === 'modal-backdrop') {
      if (e.target === target) closeModal();
      return;
    }
    if (action === 'term') { e.preventDefault(); showGlossary(target.dataset.term); return; }
    if (action === 'start-tour') { e.preventDefault(); startTour(); return; }
    if (action === 'tour-next') { e.preventDefault(); state.tourStep = Math.min(state.tourStep + 1, TOUR_STEPS.length); renderTour(); return; }
    if (action === 'tour-prev') { e.preventDefault(); state.tourStep = Math.max(1, state.tourStep - 1); renderTour(); return; }
    if (action === 'tour-skip' || action === 'tour-done') { e.preventDefault(); closeTour(); return; }
    if (action === 'dismiss-browser-banner') { e.preventDefault(); $('#browser-banner').classList.add('hidden'); return; }
    if (action === 'new-workspace' || action === 'recover-home') { e.preventDefault(); clearWorkspaceAndReload(); return; }
    if (action === 'copy-workspace-link') { e.preventDefault(); copyWorkspaceLink(); return; }
    if (action === 'delete-workspace') { e.preventDefault(); openDeleteWorkspaceModal(); return; }
    if (action === 'confirm-delete-workspace') { e.preventDefault(); confirmDeleteWorkspace(); return; }
    if (action === 'delete-analysis') { e.preventDefault(); openDeleteAnalysisModal(); return; }
    if (action === 'confirm-delete-analysis') { e.preventDefault(); confirmDeleteAnalysis(); return; }
    if (action === 'new-project') { e.preventDefault(); newProjectModal(); return; }
    if (action === 'open-example') { e.preventDefault(); openDemo(); return; }
    if (action === 'privacy') { e.preventDefault(); openPrivacyModal(); return; }
    if (action === 'go-home') { e.preventDefault(); goHome(); return; }
    if (action === 'open-project') { e.preventDefault(); openProjectFromHome(target.dataset.id); return; }
    if (action === 'rename-project') { e.preventDefault(); openRenameModal(target.dataset.projectId || (state.project && state.project.id), target.dataset.projectName); return; }
    if (action === 'delete-project') { e.preventDefault(); openDeleteModal(target.dataset.projectId || (state.project && state.project.id), target.dataset.projectName); return; }
    if (action === 'confirm-new-project') { e.preventDefault(); createProject(); return; }
    if (action === 'confirm-rename') { e.preventDefault(); confirmRename(); return; }
    if (action === 'confirm-delete') { e.preventDefault(); confirmDelete(); return; }
    if (action === 'confirm-remove-paper') { e.preventDefault(); confirmRemovePaper(); return; }
    if (action === 'close-modal') { e.preventDefault(); closeModal(); return; }
    if (action === 'goto-step') {
      e.preventDefault();
      const step = Number(target.dataset.step);
      if (step >= 1 && step <= 4 && state.project) {
        if (step === 4) ensureActiveTopic();
        if (state.argumentDirty && state.step === 4 && step !== 4) saveArgument(true);
        setStep(step);
      }
      return;
    }
    if (action === 'skip-direction') { e.preventDefault(); saveDirectionNow().then(() => setStep(2)); return; }
    if (action === 'save-direction') { e.preventDefault(); saveDirectionNow(true); return; }
    if (action === 'next-upload') { e.preventDefault(); saveDirectionNow().then(() => setStep(2)); return; }
    if (action === 'choose-files') { e.preventDefault(); chooseFiles(); return; }
    if (action === 'add-metadata') { e.preventDefault(); openMetadataModal(''); return; }
    if (action === 'edit-metadata') { e.preventDefault(); openMetadataModal(target.dataset.id); return; }
    if (action === 'import-metadata') { e.preventDefault(); importMetadata(); return; }
    if (action === 'save-metadata') { e.preventDefault(); savePaperMetadata(); return; }
    if (action === 'retry-upload') { e.preventDefault(); retryUpload(); return; }
    if (action === 'retry-one-upload') { e.preventDefault(); retrySingleUpload(target.dataset.name); return; }
    if (action === 'clear-pending-upload') { e.preventDefault(); clearPendingUpload(); return; }
    if (action === 'upload-keep-both') { e.preventDefault(); retryUpload({ confirm_similar: 'true' }); return; }
    if (action === 'upload-merge-similar') {
      e.preventDefault();
      const select = $('#similar-merge-target');
      const mergeId = select ? select.value : '';
      retryUpload({ merge_paper_id: mergeId });
      return;
    }
    if (action === 'upload-cancel-similar') { e.preventDefault(); clearPendingUpload(); return; }
    if (action === 'metadata-keep-both') {
      e.preventDefault();
      submitMetadata(state.pendingMetadata || {}, { confirm_similar: true });
      return;
    }
    if (action === 'metadata-merge-similar') {
      e.preventDefault();
      const select = $('#metadata-merge-target');
      submitMetadata(state.pendingMetadata || {}, { merge_paper_id: select ? select.value : '' });
      return;
    }
    if (action === 'locate-evidence') { e.preventDefault(); locateEvidence(target.dataset.id); return; }
    if (action === 'open-pdf') { e.preventDefault(); openEvidencePdf(target.dataset.paper, target.dataset.page); return; }
    if (action === 'remove-paper') { e.preventDefault(); openRemovePaper(target.dataset.id, target.dataset.name, target.dataset.status); return; }
    if (action === 'start-analysis') { e.preventDefault(); startAnalysis(false); return; }
    if (action === 'confirm-reanalysis') { e.preventDefault(); closeModal(); startAnalysis(true); return; }
    if (action === 'toggle-why') {
      e.preventDefault();
      const id = target.dataset.id;
      if (state.openWhy.has(id)) state.openWhy.delete(id); else state.openWhy.add(id);
      renderWizard();
      return;
    }
    if (action === 'filter-type') { e.preventDefault(); state.gapType = target.dataset.value; renderWizard(); return; }
    if (action === 'filter-conf') { e.preventDefault(); state.gapConf = target.dataset.value; renderWizard(); return; }
    if (action === 'clear-gap-filters') { e.preventDefault(); state.gapType = '全部类型'; state.gapConf = '全部置信度'; renderWizard(); return; }
    if (action === 'gap-view') { e.preventDefault(); state.gapView = target.dataset.view; renderWizard(); return; }
    if (action === 'generate-topics') { e.preventDefault(); generateTopics(false); return; }
    if (action === 'confirm-topics') { e.preventDefault(); closeModal(); generateTopics(true); return; }
    if (action === 'goto-workspace') { e.preventDefault(); gotoWorkspace(target.dataset.gap); return; }
    if (action === 'select-topic') { e.preventDefault(); selectTopic(target.dataset.id); return; }
    if (action === 'save-argument') { e.preventDefault(); saveArgument(false); return; }
    if (action === 'save-gap-note') { e.preventDefault(); saveGapNote(target.dataset.id); return; }
    if (action === 'open-export') { e.preventDefault(); openExport(target.dataset.kind || 'report'); return; }
    if (action === 'export-tab') { e.preventDefault(); switchExportTab(target.dataset.kind); return; }
    if (action === 'reload-export') { e.preventDefault(); loadExport(state.exportKind); return; }
    if (action === 'copy-export') { e.preventDefault(); copyExport(); return; }
    if (action === 'download-export') { e.preventDefault(); downloadExport(); return; }
    if (action === 'ws-tab') {
      e.preventDefault();
      const nextTab = target.dataset.tab;
      if (state.wsTab === 'outline' && nextTab !== 'outline' && state.outlineDirty) {
        saveOutline(true).then(ok => {
          if (ok) { state.wsTab = nextTab; renderWorkspace(); }
        });
        return;
      }
      state.wsTab = nextTab;
      renderWorkspace();
      return;
    }
    if (action === 'ws-select-gap') { e.preventDefault(); selectWorkspaceGap(target.dataset.id); return; }
    if (action === 'ws-select-paper') { e.preventDefault(); state.activePaperId = target.dataset.id; state.wsDetailType = 'paper'; renderWorkspace(); return; }
    if (action === 'ws-select-topic') { e.preventDefault(); selectWorkspaceTopic(target.dataset.id); return; }
    if (action === 'generate-outline') { e.preventDefault(); generateOutline(); return; }
    if (action === 'save-outline') { e.preventDefault(); saveOutline(false); return; }
    if (action === 'go-wizard') { e.preventDefault(); leaveWorkspace(); return; }
    if (action === 'edit-argument') { e.preventDefault(); closeModal(); setStep(4); showScreen('wizard'); writeHash('wizard'); renderWizard(); return; }
  }

  function handleChange(e) {
    const target = e.target.closest('[data-action="toggle-gap"]');
    if (!target) return;
    toggleGap(target.dataset.id, target.checked);
  }

  function handleInput(e) {
    const direction = e.target.closest('[data-direction-field]');
    if (direction) {
      if (!state.project) return;
      state.project.direction = state.project.direction || {};
      state.project.direction[direction.dataset.directionField] = direction.value;
      setSaveStatus('unsaved');
      scheduleDirectionSave();
      return;
    }
    const arg = e.target.closest('[data-arg-field]');
    if (arg) {
      state.argumentDirty = true;
      state.argumentRevision += 1;
      const hint = $('#arg-save-hint');
      if (hint) hint.textContent = '有未保存修改（正在自动保存…）';
      setSaveStatus('unsaved');
      clearTimeout(state.argumentTimer);
      state.argumentTimer = setTimeout(() => saveArgument(true), 1400);
      return;
    }
    const outlineField = e.target.closest('[data-outline-field]');
    if (outlineField) {
      if (!state.project || !state.project.outline) return;
      const index = Number(outlineField.dataset.index);
      const section = (state.project.outline.sections || [])[index];
      if (!section) return;
      section[outlineField.dataset.outlineField] = outlineField.value;
      state.outlineDirty = true;
      setSaveStatus('unsaved');
    }
  }

  function handleKeydown(e) {
    if (e.key === 'Escape' && $('#modal-root') && $('#modal-root').children.length) {
      closeModal();
      return;
    }
    if (e.key === 'Enter') {
      const id = e.target && e.target.id;
      if (id === 'new-project-name') { e.preventDefault(); createProject(); }
      else if (id === 'rename-project-name') { e.preventDefault(); confirmRename(); }
    }
    if ((e.key === 'Enter' || e.key === ' ') && e.target && e.target.id === 'dropzone') {
      e.preventDefault();
      chooseFiles();
    }
  }

  function handleDragOver(e) {
    const zone = $('#dropzone');
    if (!zone) return;
    e.preventDefault();
    zone.classList.add('dragover');
  }

  function handleDragLeave(e) {
    const zone = $('#dropzone');
    if (!zone) return;
    if (!zone.contains(e.relatedTarget)) zone.classList.remove('dragover');
  }

  function handleDrop(e) {
    const zone = $('#dropzone');
    if (!zone) return;
    e.preventDefault();
    zone.classList.remove('dragover');
    if (state.uploadBusy) return;
    const files = Array.from(e.dataTransfer.files || []);
    uploadFiles(files);
  }

  function handleFileInput(e) {
    const files = Array.from(e.target.files || []);
    e.target.value = '';
    if (files.length) uploadFiles(files);
  }

  function chooseFiles() {
    if (state.uploadBusy) return;
    const input = $('#file-input');
    if (input) input.click();
  }

  async function goHome() {
    clearTimeout(state.directionTimer);
    clearTimeout(state.argumentTimer);
    if (state.argumentDirty && state.screen === 'wizard' && state.step === 4) {
      await saveArgument(true);
    }
    if (state.outlineDirty && state.screen === 'workspace') {
      await saveOutline(true);
    }
    state.project = null;
    state.activeGapId = null;
    state.activeTopicId = null;
    state.argumentDirty = false;
    state.outlineDirty = false;
    state.pendingFiles = [];
    state.analyzing = false;
    stopAnalysisPolling();
    state.analysisStatus = null;
    state.tourStep = 0;
    const tourRoot = $('#tour-root');
    if (tourRoot) tourRoot.innerHTML = '';
    const glossary = document.getElementById('glossary-overlay');
    if (glossary) glossary.remove();
    closeModal();
    history.replaceState(null, '', location.pathname + location.search);
    showScreen('home');
    try { await loadProjects(); } catch (e) { if (!state.workspaceInvalid) toast(e.message, 'error'); }
  }

  async function openProjectFromHome(id) {
    try {
      await openProject(id, 'wizard');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function ensureActiveTopic() {
    if (!state.project) return;
    if (!state.activeTopicId) {
      const topic = (state.project.topics || []).find(t => t.selected) || (state.project.topics || [])[0];
      if (topic) state.activeTopicId = topic.id;
    }
    if (!state.activeGapId) state.activeGapId = firstGapId(state.project);
  }

  function scheduleDirectionSave() {
    clearTimeout(state.directionTimer);
    state.directionTimer = setTimeout(() => { saveDirectionNow(false); }, 800);
  }

  async function saveDirectionNow(showToast) {
    if (!state.project) return;
    clearTimeout(state.directionTimer);
    setSaveStatus('saving', '保存中…');
    const latestDirection = state.project.direction || {};
    const latestName = state.project.name;
    const previousStatus = state.project.status;
    try {
      const project = await api('/api/projects/' + encodeURIComponent(state.project.id), {
        method: 'PATCH',
        json: { direction: latestDirection },
      });
      state.project = project;
      state.project.name = latestName;
      // Keep any edits typed while the request was in flight.
      state.project.direction = state.project.direction || {};
      Object.keys(latestDirection).forEach(key => {
        state.project.direction[key] = latestDirection[key];
      });
      setSaveStatus('saved');
      if (state.project.status === 'needs_reanalysis' && previousStatus !== 'needs_reanalysis' && hasAnalysis()) {
        toast('方向已修改，当前结果待重算；已保留现有结果。', 'error');
      } else if (showToast) {
        toast('方向设定已保存。', 'success');
      }
      if (state.screen === 'wizard') {
        const banner = $('#wizard-banner');
        if (banner) banner.innerHTML = staleBannerHtml() + analysisNoticeHtml();
      }
    } catch (e) {
      setSaveStatus('error');
      if (showToast) toast(e.message, 'error');
    }
  }

  function openRenameModal(projectId, projectName) {
    if (!projectId) return;
    let name = projectName;
    if (!name && state.project && state.project.id === projectId) name = state.project.name;
    showModal({
      title: '编辑项目名',
      subtitle: '只修改名称，不影响文献、证据与选题。',
      body: '<div class="field"><label for="rename-project-name">项目名</label>' +
        '<input class="input" id="rename-project-name" maxlength="80" value="' + attr(name || '') + '">' +
        '<div class="hint">最多 80 个字符。</div></div>',
      footer: '<button class="btn ghost" data-action="close-modal">取消</button>' +
        '<button class="btn primary" data-action="confirm-rename">保存名称</button>',
    });
    state.modalProjectId = projectId;
    setTimeout(() => {
      const input = $('#rename-project-name');
      if (input) { input.focus(); input.select(); }
    }, 20);
  }

  async function confirmRename() {
    const projectId = state.modalProjectId;
    const input = $('#rename-project-name');
    const name = input ? input.value.trim() : '';
    if (!projectId) { closeModal(); return; }
    if (!name) { toast('项目名不能为空。', 'error'); return; }
    try {
      setSaveStatus('saving', '保存中…');
      await api('/api/projects/' + encodeURIComponent(projectId), {
        method: 'PATCH', json: { name: name },
      });
      closeModal();
      if (state.project && state.project.id === projectId) {
        state.project.name = name;
        if (state.screen === 'wizard') renderWizard();
        if (state.screen === 'workspace') renderWorkspace();
      }
      await loadProjects();
      setSaveStatus('saved');
      toast('项目名已更新。', 'success');
    } catch (e) {
      setSaveStatus('error');
      toast(e.message, 'error');
    }
  }

  function openDeleteModal(projectId, projectName) {
    if (!projectId) return;
    let name = projectName || (state.project && state.project.id === projectId ? state.project.name : '该项目');
    state.modalProjectId = projectId;
    state.deleteScope = 'project';
    state.deleteId = projectId;
    state.deleteName = name;
    showModal({
      title: '删除项目',
      subtitle: '删除后无法在应用内恢复。',
      body: '<div class="notice bad"><strong>将删除：</strong>项目记录、上传的 PDF、逐页文本、证据、缺口、候选选题、论证卡与提纲。</div>' +
        '<p class="small">项目：<strong>' + esc(name) + '</strong></p>' +
        '<div class="notice warn">MVP 不额外保留备份，也不会调用外部服务。请确认已经导出需要的内容。</div>',
      footer: '<button class="btn ghost" data-action="close-modal">取消</button>' +
        '<button class="btn danger" data-action="confirm-delete">确认删除</button>',
    });
  }

  async function confirmDelete() {
    const projectId = state.modalProjectId;
    if (!projectId) { closeModal(); return; }
    try {
      const data = await api('/api/projects/' + encodeURIComponent(projectId), { method: 'DELETE' });
      const wasCurrent = state.project && state.project.id === projectId;
      closeModal();
      if (wasCurrent) {
        state.project = null;
        state.activeGapId = null;
        state.activeTopicId = null;
        state.pendingFiles = [];
        showScreen('home');
        history.replaceState(null, '', location.pathname + location.search);
      }
      await loadProjects();
      if (data && data.deletion_receipt) showReceiptModal('项目删除回执', data.deletion_receipt);
      toast('项目及本地文件已删除。', 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function openRemovePaper(paperId, name, status) {
    if (!paperId) return;
    state.modalPaperId = paperId;
    state.modalPaperStatus = status || '';
    const parsed = status === 'parsed';
    showModal({
      title: '移除文献',
      subtitle: parsed ? '移除后会保留其余结果，但项目标记为待重算。' : '该文件尚未成功解析。',
      body: '<p class="small">将移除：<strong>' + esc(name || '该 PDF') + '</strong></p>' +
        (parsed
          ? '<div class="notice warn">该文献的原始 PDF、逐页文本与该文献的证据会删除；其他文献与结果保留。' +
            '引用该文献的缺口/选题/提纲会被清理或标记失效，项目状态变为“结果待重算”，提示“文献已变更，结果待重算”。' +
            '不会静默清空全部结果。</div>'
          : '<div class="notice info">该文件不是已解析文献，现有分析结果不受影响。</div>'),
      footer: '<button class="btn ghost" data-action="close-modal">取消</button>' +
        '<button class="btn danger" data-action="confirm-remove-paper">确认移除</button>',
    });
  }

  async function confirmRemovePaper() {
    const paperId = state.modalPaperId;
    const wasParsed = state.modalPaperStatus === 'parsed';
    if (!paperId || !state.project) { closeModal(); return; }
    try {
      const project = await api(
        '/api/projects/' + encodeURIComponent(state.project.id) + '/papers/' + encodeURIComponent(paperId),
        { method: 'DELETE' }
      );
      state.project = project;
      state.activePaperId = null;
      if (wasParsed) {
        state.activeGapId = firstGapId(project);
        state.activeTopicId = (project.argument && project.argument.topic_id) || null;
        state.argumentDirty = false;
      }
      const receipt = project.deletion_receipt;
      closeModal();
      setStep(2);
      if (receipt) showReceiptModal('文献删除回执', receipt);
      toast(wasParsed
        ? '文献已移除；其余结果保留，项目标记“文献已变更，结果待重算”。'
        : '未解析成功的文件已移除。', 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  async function uploadFiles(files, fields, options) {
    files = Array.from(files || []);
    if (!state.project || !files.length || state.uploadBusy) return;
    const opts = options || {};
    const keepPending = !!opts.keepPending;
    state.uploadBusy = true;
    state.uploadErrors = [];
    if (!keepPending) {
      state.pendingFiles = files.slice();
      state.pendingFields = fields || {};
    }
    if (state.screen !== 'wizard') { showScreen('wizard'); }
    state.step = 2;
    renderWizard();
    const form = new FormData();
    const allFields = fields || state.pendingFields || {};
    Object.keys(allFields).forEach(key => form.append(key, allFields[key]));
    files.forEach(file => form.append('files', file, file.name));
    try {
      const data = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/papers', {
        method: 'POST',
        body: form,
      });
      state.project = data;
      state.uploadErrors = data.upload_errors || [];
      state.uploadBusy = false;
      const uploadedNames = new Set(files.map(file => file.name));
      const failedNames = new Set(
        state.uploadErrors.map(item => item.filename).filter(Boolean)
      );
      state.pendingFiles = state.pendingFiles.filter(file =>
        !uploadedNames.has(file.name) || failedNames.has(file.name)
      );
      state.pendingFields = state.pendingFiles.length ? state.pendingFields : {};
      state.uploadSimilar = [];
      closeModal();
      renderWizard();
      const parsed = (data.papers || []).filter(p => p.status === 'parsed').length;
      const duplicateCount = (data.duplicates || []).length;
      const mergedCount = (data.merged || []).length;
      const notices = [];
      if (duplicateCount) notices.push('自动合并精确重复（哈希/DOI）' + duplicateCount + ' 篇');
      if (mergedCount) notices.push('合并重复/相似文献 ' + mergedCount + ' 篇');
      if (state.uploadErrors.length) notices.push(state.uploadErrors.length + ' 个文件需要处理');
      if (notices.length) {
        toast(notices.join('；') + '。当前 ' + parsed + ' 篇 PDF 已解析。', state.uploadErrors.length ? 'error' : 'success');
      } else {
        toast('上传完成：当前 ' + parsed + ' 篇 PDF 已解析。', 'success');
      }
    } catch (e) {
      state.uploadBusy = false;
      if (e.code === 'similar_title') {
        state.uploadSimilar = (e.extra && e.extra.similar_title) || [];
        if (e.extra && e.extra.upload_errors) state.uploadErrors = e.extra.upload_errors;
        renderWizard();
        showSimilarUploadModal();
        return;
      }
      if (e.extra && e.extra.upload_errors) state.uploadErrors = e.extra.upload_errors;
      if (!state.uploadErrors.length) {
        state.uploadErrors = [{
          filename: '（本次上传）',
          message: e.message || '上传失败，请重试。',
          code: e.code || 'upload_failed',
        }];
      }
      renderWizard();
      if (e.code === 'project_limit') {
        showProjectLimit(e);
        return;
      }
      toast(e.message, 'error');
    }
  }

  function retryUpload(fields) {
    if (!state.pendingFiles.length) { toast('没有待重试的文件。', 'error'); return; }
    uploadFiles(state.pendingFiles.slice(), fields || state.pendingFields || {}, {});
  }

  function retrySingleUpload(name) {
    const file = state.pendingFiles.find(item => item.name === name);
    if (!file) { toast('该文件不在待重试清单中。', 'error'); return; }
    uploadFiles([file], state.pendingFields || {}, { keepPending: true });
  }

  function clearPendingUpload() {
    state.pendingFiles = [];
    state.pendingFields = {};
    state.uploadErrors = [];
    state.uploadSimilar = [];
    closeModal();
    renderWizard();
    toast('已放弃未完成的上传清单；已保存的文献不受影响。');
  }

  function showSimilarUploadModal() {
    const candidates = state.uploadSimilar || [];
    if (!candidates.length) return;
    const uniqueTargets = [];
    candidates.forEach(item => {
      if (!uniqueTargets.some(target => target.paper_id === item.paper_id)) {
        uniqueTargets.push(item);
      }
    });
    const options = uniqueTargets.map(item =>
      '<option value="' + attr(item.paper_id) + '">' + esc(item.candidate_title || item.paper_id) +
      '（相似度 ' + Math.round((item.similarity || 0) * 100) + '%）</option>').join('');
    showModal({
      title: '标题相似，请选择合并或保留',
      subtitle: '相似度 >0.9 不会自动合并，必须由你确认。',
      body: '<div class="notice warn"><strong>以下文件标题与已有文献高度相似：</strong></div>' +
        '<ul class="small">' + candidates.map(item =>
          '<li>' + esc(item.filename) + ' → 《' + esc(item.candidate_title) + '》 · 相似度 ' +
          Math.round((item.similarity || 0) * 100) + '%</li>').join('') + '</ul>' +
        (uniqueTargets.length > 1
          ? '<div class="field"><label for="similar-merge-target">合并到哪一条已有文献？</label>' +
            '<select class="select" id="similar-merge-target">' + options + '</select></div>'
          : '<input type="hidden" id="similar-merge-target" value="' + attr(uniqueTargets[0].paper_id) + '">') +
        '<div class="notice info">“合并”会保留已有条目并补齐其中为空的元数据；本次上传的新 PDF 不新增条目。' +
        '“保留两者”会把本次文件保存为新的独立文献。原始已保存文件不会被删除。</div>',
      footer: '<button class="btn ghost" data-action="upload-cancel-similar">取消本次上传</button>' +
        '<button class="btn" data-action="upload-merge-similar">合并到已有文献</button>' +
        '<button class="btn primary" data-action="upload-keep-both">保留两者</button>',
    });
  }

  function collectMetadataForm() {
    const value = id => {
      const el = $('#' + id);
      return el ? el.value.trim() : '';
    };
    return {
      title: value('meta-title'),
      authors: value('meta-authors'),
      year: value('meta-year'),
      venue: value('meta-venue'),
      doi: value('meta-doi'),
      abstract: value('meta-abstract'),
    };
  }

  function openMetadataModal(paperId) {
    const paper = paperId
      ? ((state.project.papers || []).find(p => p.id === paperId) || null)
      : null;
    state.metadataPaperId = paperId || '';
    const isEdit = !!paper;
    showModal({
      title: isEdit ? '编辑文献元数据' : '粘贴题录（摘要级 / 未验证）',
      subtitle: isEdit
        ? '只修改元数据，不改变 PDF、逐页文本或已有证据。'
        : '只有题录/摘要，没有全文；不会产生证据，也不会进入正式缺口或选题。',
      wide: true,
      body: [
        '<div class="' + (isEdit ? 'notice info' : 'import-metadata-note') + '">' +
        (isEdit
          ? '元数据字段可留空；空值不会被编造。'
          : '标题必填；作者、年份、期刊/会议、DOI、摘要可选。缺失字段保持为空，系统不会编造。') +
        '</div>',
        '<div class="form-grid">',
        '<div class="field full"><label for="meta-title">标题 <span class="optional">必填</span></label>' +
        '<input class="input" id="meta-title" maxlength="500" value="' + attr(paper ? paper.title : '') + '"></div>',
        '<div class="field"><label for="meta-authors">作者</label>' +
        '<input class="input" id="meta-authors" maxlength="1000" value="' + attr(paper ? paper.authors : '') + '"></div>',
        '<div class="field"><label for="meta-year">年份</label>' +
        '<input class="input" id="meta-year" inputmode="numeric" maxlength="4" value="' + attr(paper && paper.year ? paper.year : '') + '"></div>',
        '<div class="field"><label for="meta-venue">期刊 / 会议</label>' +
        '<input class="input" id="meta-venue" maxlength="300" value="' + attr(paper ? paper.venue : '') + '"></div>',
        '<div class="field"><label for="meta-doi">DOI</label>' +
        '<input class="input" id="meta-doi" maxlength="200" value="' + attr(paper ? paper.doi : '') + '"></div>',
        '<div class="field full"><label for="meta-abstract">摘要</label>' +
        '<textarea class="textarea" id="meta-abstract" maxlength="5000">' + esc(paper ? paper.abstract : '') + '</textarea></div>',
        '</div>',
        '<div class="notice info"><button class="btn tiny ghost" data-action="term" data-term="metadata">摘要级/未验证说明</button>' +
        '<button class="btn tiny ghost" data-action="term" data-term="evidence">证据定位说明</button></div>',
      ].join(''),
      footer: '<button class="btn ghost" data-action="close-modal">取消</button>' +
        '<button class="btn primary" data-action="' + (isEdit ? 'save-metadata' : 'import-metadata') + '">' +
        (isEdit ? '保存元数据' : '导入题录') + '</button>',
    });
    setTimeout(() => {
      const input = $('#meta-title');
      if (input) { input.focus(); if (isEdit) input.select(); }
    }, 20);
  }

  async function submitMetadata(body, extra) {
    if (!state.project) return;
    const payload = Object.assign({}, body, extra || {});
    try {
      let data;
      if (state.metadataPaperId) {
        data = await api('/api/projects/' + encodeURIComponent(state.project.id) +
          '/papers/' + encodeURIComponent(state.metadataPaperId), {
          method: 'PATCH', json: payload,
        });
      } else {
        data = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/papers/metadata', {
          method: 'POST', json: payload,
        });
      }
      state.project = data;
      state.metadataPaperId = '';
      state.pendingMetadata = null;
      state.metadataSimilar = [];
      closeModal();
      renderWizard();
      if (data.duplicate) {
        toast('题录与已有文献重复，已合并元数据（保留已有条目）。', 'success');
      } else if (Object.keys(extra || {}).length) {
        toast('题录已按你的选择保存。', 'success');
      } else if (state.lastMetadataCreated) {
        state.lastMetadataCreated = false;
        toast('题录已导入：摘要级/未验证，不产生证据。', 'success');
      } else {
        toast('文献元数据已保存。', 'success');
      }
    } catch (e) {
      if (e.code === 'similar_title') {
        state.pendingMetadata = body;
        state.metadataSimilar = (e.extra && e.extra.similar_title) || [];
        showMetadataSimilarModal();
        return;
      }
      state.lastMetadataCreated = false;
      toast(e.message, 'error');
    }
  }

  function showMetadataSimilarModal() {
    const candidates = state.metadataSimilar || [];
    const uniqueTargets = [];
    candidates.forEach(item => {
      if (!uniqueTargets.some(target => target.paper_id === item.paper_id)) uniqueTargets.push(item);
    });
    const options = uniqueTargets.map(item =>
      '<option value="' + attr(item.paper_id) + '">' + esc(item.candidate_title || item.paper_id) +
      '（相似度 ' + Math.round((item.similarity || 0) * 100) + '%）</option>').join('');
    showModal({
      title: '题录标题相似，请选择合并或保留',
      subtitle: '相似度 >0.9 不会自动合并，必须由你确认。',
      body: '<div class="notice warn"><strong>与以下已有文献标题高度相似：</strong></div>' +
        '<ul class="small">' + candidates.map(item =>
          '<li>《' + esc(item.candidate_title) + '》 · 相似度 ' +
          Math.round((item.similarity || 0) * 100) + '%</li>').join('') + '</ul>' +
        (uniqueTargets.length > 1
          ? '<div class="field"><label for="metadata-merge-target">合并到哪一条已有文献？</label>' +
            '<select class="select" id="metadata-merge-target">' + options + '</select></div>'
          : '<input type="hidden" id="metadata-merge-target" value="' + attr(uniqueTargets[0].paper_id) + '">') +
        '<div class="notice info">合并会补齐已有条目中为空的元数据；保留两者会新增一条摘要级记录。</div>',
      footer: '<button class="btn ghost" data-action="close-modal">取消</button>' +
        '<button class="btn" data-action="metadata-merge-similar">合并到已有文献</button>' +
        '<button class="btn primary" data-action="metadata-keep-both">保留两者</button>',
    });
  }

  function savePaperMetadata() {
    const body = collectMetadataForm();
    if (!body.title) { toast('标题不能为空。', 'error'); return; }
    submitMetadata(body, {});
  }

  function importMetadata() {
    const body = collectMetadataForm();
    if (!body.title) { toast('题录至少需要标题。', 'error'); return; }
    state.metadataPaperId = '';
    state.lastMetadataCreated = true;
    submitMetadata(body, {});
  }

  function stopAnalysisPolling() {
    if (state.analysisTimer) {
      clearInterval(state.analysisTimer);
      state.analysisTimer = null;
    }
  }

  function startAnalysisPolling() {
    stopAnalysisPolling();
    const projectId = state.project && state.project.id;
    if (!projectId) return;
    state.analysisStatus = {
      state: 'running', stage: 'preparing', progress: 0, eta_seconds: 0,
      processed_papers: 0, total_papers: parsedPapers().length,
      message: '正在准备分析',
    };
    const poll = async () => {
      if (!state.project || !state.analyzing) return;
      try {
        const data = await api('/api/projects/' + encodeURIComponent(projectId) + '/analyze/status');
        if (data && data.job) {
          state.analysisStatus = data.job;
          updateAnalysisProgressDom();
        }
      } catch (e) { /* polling is best-effort */ }
    };
    poll();
    state.analysisTimer = setInterval(poll, 800);
  }

  function preservedSummary(preserved) {
    const data = preserved || {};
    const bits = [];
    if (data.gap_selections) bits.push('缺口勾选 ' + data.gap_selections + ' 条');
    if (data.gap_notes) bits.push('缺口备注 ' + data.gap_notes + ' 条');
    if (data.topics_restored) bits.push('候选选题 ' + data.topics_restored + ' 个');
    if (data.argument === 'restored') bits.push('已编辑论证卡');
    if (data.argument === 'unmatched') bits.push('论证卡未匹配');
    if (data.outline === 'restored') bits.push('有效提纲章节');
    if (data.outline === 'unmatched') bits.push('提纲未匹配');
    if (Array.isArray(data.messages)) bits.push(...data.messages);
    return bits.join('；');
  }

  function showAnalysisBusy(error) {
    const extra = (error && error.extra) || {};
    showModal({
      title: '工作区已有分析任务',
      subtitle: '同一工作区同一时间只允许 1 个分析任务。',
      body: '<div class="notice warn"><strong>' + esc(error.message || '已有分析任务在运行。') + '</strong></div>' +
        '<p class="small">请等待当前任务完成后再试' +
        (extra.retry_after ? '（建议约 ' + Number(extra.retry_after) + ' 秒后重试）' : '') +
        '。两个请求不会同时执行，也不会重复写入结果。</p>',
      footer: '<button class="btn ghost" data-action="close-modal">知道了</button>' +
        '<button class="btn primary" data-action="start-analysis">重试分析</button>',
    });
  }

  async function startAnalysis(confirmReset) {
    if (!state.project || state.analyzing) return;
    const wasWorkspace = state.screen === 'workspace';
    state.analyzing = true;
    state.uploadErrors = [];
    state.partialNotice = '';
    state.preservedNotice = '';
    startAnalysisPolling();
    if (wasWorkspace) renderWorkspace(); else renderWizard();
    try {
      const payload = { direction: state.project.direction || {} };
      if (confirmReset) payload.confirm_reset = true;
      const project = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/analyze', {
        method: 'POST', json: payload,
      });
      state.project = project;
      state.analyzing = false;
      stopAnalysisPolling();
      state.analysisStatus = null;
      state.activeGapId = firstGapId(project);
      state.activeTopicId = (project.argument && project.argument.topic_id) || null;
      state.activePaperId = null;
      state.argumentDirty = false;
      state.outlineDirty = false;
      state.gapView = 'top';
      state.gapType = '全部类型';
      state.gapConf = '全部置信度';
      state.partialNotice = project.partial ? (project.partial_reason || '分析超时，已保留部分结果。') : '';
      state.preservedNotice = preservedSummary(project.preserved_edits);
      if (!confirmReset) state.preservedNotice = '';
      if (wasWorkspace) {
        renderWorkspace();
      } else {
        state.step = 3;
        persistStep(project, 3);
        renderWizard();
      }
      setSaveStatus('saved');
      if (project.partial) {
        toast('部分结果已保存：分析超时，已完成部分保留；可重试。', 'error');
      } else if (confirmReset) {
        toast(state.preservedNotice
          ? '已重新分析，并保留：' + state.preservedNotice
          : '已重新分析；未检测到需要保留的用户编辑。', 'success');
      } else if (!project.evidence.length) {
        toast('分析完成，但没有抽到线索句；不会生成假缺口。', 'error');
      } else if (!project.stats.formal_count) {
        toast('分析完成：没有正式缺口，仅有待验证假设。', 'error');
      } else {
        toast('分析完成：' + project.stats.formal_count + ' 条正式缺口，' + project.stats.hypothesis_count + ' 条待验证假设。', 'success');
      }
    } catch (e) {
      state.analyzing = false;
      stopAnalysisPolling();
      state.analysisStatus = null;
      if (wasWorkspace) renderWorkspace(); else renderWizard();
      if (e.code === 'needs_confirmation') {
        showReanalysisConfirm(e);
        return;
      }
      if (e.code === 'analysis_in_progress') {
        showAnalysisBusy(e);
        return;
      }
      toast(e.message, 'error');
    }
  }

  function showReanalysisConfirm(error) {
    const extra = (error && error.extra) || {};
    const items = (extra.reset_items || []).map(item => '<li>' + esc(item) + '</li>').join('');
    const preserve = (extra.preserve_items || [
      '缺口勾选与备注（按归一化标题/关键词/类型匹配回填）',
      '已编辑论证卡（按选题标题与缺口匹配回填）',
      '仍有效的综述提纲章节',
    ]).map(item => '<li>' + esc(item) + '</li>').join('');
    showModal({
      title: '重新分析会重算已有结果',
      subtitle: '不会静默清空；确认后才会重算，并默认尽量保留你的编辑。',
      body: [
        '<div class="notice warn"><strong>会重算：</strong></div>',
        items ? '<ul class="small">' + items + '</ul>' : '<p class="small">现有分析结果将被重算。</p>',
        '<div class="notice ok"><strong>默认保留（preserve_edits=true）：</strong></div>',
        '<ul class="small">' + preserve + '</ul>',
        '<div class="notice info">匹配不到的编辑会在重算回执中说明，不会静默丢弃。原始 PDF 与已上传文献不会删除。也可以先取消，继续使用现有结果。</div>',
        '<button class="btn tiny ghost" data-action="term" data-term="preserve">查看重算保留规则</button>',
      ].join(''),
      footer: '<button class="btn ghost" data-action="close-modal">取消，保留现有结果</button>' +
        '<button class="btn danger" data-action="confirm-reanalysis">确认并重新分析</button>',
    });
  }

  async function toggleGap(gapId, checked) {
    if (!state.project) return;
    const selected = (state.project.gaps || []).filter(g => g.selected);
    if (checked && selected.length >= MAX_SELECTED_GAPS) {
      toast('最多选择 ' + MAX_SELECTED_GAPS + ' 条缺口。', 'error');
      renderWizard();
      return;
    }
    try {
      setSaveStatus('saving', '保存选择…');
      const project = await api(
        '/api/projects/' + encodeURIComponent(state.project.id) + '/gaps/' + encodeURIComponent(gapId),
        { method: 'PATCH', json: { selected: checked } }
      );
      state.project = project;
      setSaveStatus('saved');
      state.activeGapId = gapId;
      renderWizard();
    } catch (e) {
      renderWizard();
      toast(e.message, 'error');
    }
  }

  function showTopicsResetConfirm(error) {
    const extra = (error && error.extra) || {};
    const items = (extra.reset_items || []).map(item => '<li>' + esc(item) + '</li>').join('');
    showModal({
      title: '重新生成选题会清空已有成果',
      subtitle: '不会静默删除；只有确认后才会替换选题并清空论证卡/提纲。',
      body: [
        '<div class="notice warn"><strong>以下已有下游成果将被清空：</strong></div>',
        items ? '<ul class="small">' + items + '</ul>' : '<p class="small">已有论证卡/提纲将被清空。</p>',
        '<div class="notice info">候选选题会按当前勾选的缺口重新生成；已编辑的论证卡与提纲无法恢复。</div>',
      ].join(''),
      footer: '<button class="btn ghost" data-action="close-modal">取消，保留现有成果</button>' +
        '<button class="btn danger" data-action="confirm-topics">确认并重新生成选题</button>',
    });
  }

  async function generateTopics(confirmReset) {
    if (!state.project || state.topicsBusy) return;
    const selected = (state.project.gaps || []).filter(g => g.selected && g.formal).map(g => g.id);
    if (!selected.length) {
      toast('请先勾选至少 1 条正式缺口。', 'error');
      return;
    }
    if (selected.length > MAX_SELECTED_GAPS) {
      toast('最多选择 ' + MAX_SELECTED_GAPS + ' 条缺口。', 'error');
      return;
    }
    state.topicsBusy = true;
    renderWizard();
    try {
      const payload = { gap_ids: selected };
      if (confirmReset) payload.confirm_reset = true;
      const project = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/topics', {
        method: 'POST', json: payload,
      });
      state.project = project;
      state.topicsBusy = false;
      state.activeTopicId = ((project.topics || [])[0] || {}).id || null;
      state.activeGapId = ((project.topics || [])[0] || {}).gap_id || state.activeGapId;
      state.argumentDirty = false;
      state.outlineDirty = false;
      state.step = 4;
      persistStep(project, 4);
      renderWizard();
      if (confirmReset) {
        toast('已按确认重新生成 ' + (project.topics || []).length + ' 个候选选题；原有论证卡/提纲已清空。', 'success');
      } else {
        toast('已生成 ' + (project.topics || []).length + ' 个带证据引用的候选选题。', 'success');
      }
    } catch (e) {
      state.topicsBusy = false;
      renderWizard();
      if (e.code === 'needs_confirmation') {
        showTopicsResetConfirm(e);
        return;
      }
      toast(e.message, 'error');
    }
  }

  async function gotoWorkspace(gapId) {
    if (!state.project) return;
    if (!hasAnalysis()) { toast('先完成文献分析。', 'error'); return; }
    if (state.argumentDirty && state.screen === 'wizard' && state.step === 4) {
      await saveArgument(true);
    }
    if (gapId) {
      state.activeGapId = gapId;
      state.activePaperId = null;
      state.wsDetailType = 'gap';
    }
    enterWorkspace();
  }

  async function leaveWorkspace() {
    if (state.outlineDirty) await saveOutline(true);
    setStep(state.step || 1);
    showScreen('wizard');
    writeHash('wizard');
    renderWizard();
  }

  async function selectTopic(topicId) {
    if (!state.project || !topicId || state.argumentBusy) return;
    state.argumentBusy = true;
    renderWizard();
    try {
      const project = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/argument', {
        method: 'POST', json: { topic_id: topicId },
      });
      state.project = project;
      state.argumentBusy = false;
      state.activeTopicId = topicId;
      state.argumentDirty = false;
      state.argumentRevision += 1;
      state.step = 4;
      persistStep(project, 4);
      renderWizard();
      setSaveStatus('saved');
      toast('论证卡已生成，可直接编辑字段。', 'success');
    } catch (e) {
      state.argumentBusy = false;
      renderWizard();
      toast(e.message, 'error');
    }
  }

  function collectArgumentFields() {
    const fields = {};
    $$('[data-arg-field]').forEach(el => { fields[el.dataset.argField] = el.value; });
    return fields;
  }

  async function saveArgument(silent) {
    if (!state.project || !state.project.argument) return;
    clearTimeout(state.argumentTimer);
    const fields = collectArgumentFields();
    if (!Object.keys(fields).length) return;
    const revision = state.argumentRevision;
    if (!silent) {
      state.argumentBusy = true;
      $$('[data-action="save-argument"]').forEach(btn => { btn.disabled = true; });
      const hint = $('#arg-save-hint');
      if (hint) hint.textContent = '正在保存…';
    }
    try {
      const project = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/argument', {
        method: 'PATCH', json: fields,
      });
      state.project = project;
      updateArgumentEditedBadge();
      const unchanged = revision === state.argumentRevision;
      if (unchanged) {
        state.argumentDirty = false;
      }
      state.argumentBusy = false;
      state.exportCache = {};
      setSaveStatus(state.argumentDirty ? 'unsaved' : 'saved');
      if (silent) {
        const hint = $('#arg-save-hint');
        if (hint) hint.textContent = state.argumentDirty ? '有未保存修改（正在自动保存…）' : '修改已自动保存';
      } else if (unchanged) {
        renderWizard();
        toast('论证卡已保存。', 'success');
      } else {
        const hint = $('#arg-save-hint');
        if (hint) hint.textContent = '已保存上一版；新修改将在稍后自动保存';
        toast('论证卡已保存；检测到新修改，正在继续保存。', 'success');
        clearTimeout(state.argumentTimer);
        state.argumentTimer = setTimeout(() => saveArgument(true), 600);
      }
    } catch (e) {
      state.argumentBusy = false;
      $$('[data-action="save-argument"]').forEach(btn => { btn.disabled = false; });
      setSaveStatus('error');
      if (!silent) {
        const hint = $('#arg-save-hint');
        if (hint) hint.textContent = '保存失败，编辑内容仍在，请重试';
      }
      toast(e.message, 'error');
    }
  }

  function selectWorkspaceGap(gapId) {
    state.activeGapId = gapId;
    state.activePaperId = null;
    state.wsDetailType = 'gap';
    state.wsTab = 'gaps';
    renderWorkspace();
  }

  async function saveGapNote(gapId) {
    if (!state.project || !gapId) return;
    const input = $('#gap-note');
    if (!input) return;
    const note = input.value;
    const button = $('[data-action="save-gap-note"]');
    const hint = $('#gap-note-hint');
    if (button) button.disabled = true;
    if (hint) hint.textContent = '正在保存…';
    try {
      const project = await api(
        '/api/projects/' + encodeURIComponent(state.project.id) + '/gaps/' + encodeURIComponent(gapId),
        { method: 'PATCH', json: { note: note } }
      );
      state.project = project;
      state.activeGapId = gapId;
      state.activePaperId = null;
      state.wsDetailType = 'gap';
      renderWorkspace();
      toast(note.trim() ? '备注已保存。' : '备注已清除。', 'success');
    } catch (e) {
      if (button) button.disabled = false;
      if (hint) hint.textContent = '保存失败，请重试。';
      toast(e.message, 'error');
    }
  }

  function selectWorkspaceTopic(topicId) {
    const topic = (state.project.topics || []).find(t => t.id === topicId);
    state.activeTopicId = topicId;
    state.activePaperId = null;
    state.wsDetailType = 'topic';
    state.wsTab = 'topics';
    if (topic) state.activeGapId = topic.gap_id;
    renderWorkspace();
  }

  async function saveOutline(silent) {
    if (!state.project || !state.project.outline || state.outlineBusy) return false;
    const sections = (state.project.outline.sections || []).map(section => ({
      title: String(section.title || '').trim(),
      claim: String(section.claim || '').trim(),
      evidence_ids: section.evidence_ids || [],
    }));
    if (!sections.length) return false;
    const emptyIndex = sections.findIndex(section => !section.title || !section.claim);
    if (emptyIndex >= 0) {
      toast('第 ' + (emptyIndex + 1) + ' 节的标题和论点都不能为空。', 'error');
      return false;
    }
    state.outlineBusy = true;
    renderWorkspace();
    try {
      const project = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/outline', {
        method: 'PATCH', json: { sections: sections },
      });
      state.project = project;
      state.outlineBusy = false;
      state.outlineDirty = false;
      renderWorkspace();
      setSaveStatus('saved');
      if (!silent) {
        toast(
          project.outline && project.outline.stale
            ? '提纲已保存；过期标记保留，重新生成后才会清除。'
            : '综述提纲已保存。',
          'success'
        );
      }
      return true;
    } catch (e) {
      state.outlineBusy = false;
      renderWorkspace();
      toast(e.message, 'error');
      return false;
    }
  }

  async function generateOutline() {
    if (!state.project || state.outlineBusy) return;
    state.outlineBusy = true;
    renderWorkspace();
    try {
      const project = await api('/api/projects/' + encodeURIComponent(state.project.id) + '/outline', {
        method: 'POST', json: {},
      });
      state.project = project;
      state.outlineBusy = false;
      state.outlineDirty = false;
      renderWorkspace();
      setSaveStatus('saved');
      toast('综述提纲已生成：章节 + 论点 + 可用证据。', 'success');
    } catch (e) {
      state.outlineBusy = false;
      renderWorkspace();
      toast(e.message, 'error');
    }
  }

  // ---------------------------------------------------------------------
  // Export
  // ---------------------------------------------------------------------
  async function openExport(kind) {
    if (!state.project) return;
    if (!hasAnalysis()) {
      toast('先完成文献分析，再导出。', 'error');
      return;
    }
    if (state.argumentDirty && state.screen === 'wizard' && state.step === 4) {
      await saveArgument(true);
    }
    if ((kind || 'report') === 'outline' && state.project.outline && state.outlineDirty) {
      const saved = await saveOutline(true);
      if (!saved) return;
    }
    state.exportKind = kind || 'report';
    state.exportCache = {};
    state.exportError = '';
    state.exportLoading = true;
    showExportModal();
    loadExport(state.exportKind);
  }

  function exportTabsHtml() {
    const tabs = [
      ['report', '最终选题报告'],
      ['evidence', '证据—结论表'],
      ['audit', '审计包'],
      ['outline', '综述提纲'],
    ];
    return '<div class="export-tabs">' + tabs.map(t => (
      '<button class="chip ' + (state.exportKind === t[0] ? 'active' : '') + '" data-action="export-tab" data-kind="' + t[0] + '">' + t[1] + '</button>'
    )).join('') + '</div>';
  }

  function showExportModal() {
    const content = state.exportCache[state.exportKind];
    let body;
    if (state.exportLoading) {
      body = exportTabsHtml() + '<div class="loading-block"><span class="spinner"></span>正在生成本地 Markdown…</div>';
    } else if (state.exportError) {
      body = exportTabsHtml() + '<div class="notice bad">' + esc(state.exportError) + '</div>' +
        '<div class="empty-actions"><button class="btn" data-action="reload-export">重试</button>' +
        (state.exportKind === 'report' ? '<button class="btn primary" data-action="edit-argument">去选择选题</button>' : '') + '</div>';
    } else {
      body = exportTabsHtml() + '<pre class="export-pre" id="export-pre">' + esc((content && content.markdown) || '') + '</pre>' +
        '<div class="export-note">导出内容来自本地项目与上传文献原文；没有引用的结论不会出现在报告里。下载后可离线打开。</div>';
    }
    const canUse = !state.exportLoading && !state.exportError && !!content;
    showModal({
      title: '导出 Markdown',
      subtitle: '最终选题报告包含 0–6 节；证据表、审计包与综述提纲逐条回到文献和页码。',
      wide: true,
      body: body,
      footer: '<button class="btn ghost" data-action="close-modal">关闭</button>' +
        '<button class="btn" data-action="copy-export" ' + (canUse ? '' : 'disabled') + '>复制 Markdown</button>' +
        '<button class="btn primary" data-action="download-export" ' + (canUse ? '' : 'disabled') + '>下载 .md</button>',
    });
  }

  async function loadExport(kind) {
    if (!state.project) return;
    state.exportKind = kind;
    state.exportError = '';
    state.exportLoading = true;
    const requestId = ++state.exportRequest;
    showExportModal();
    try {
      const response = await fetch(
        '/api/projects/' + encodeURIComponent(state.project.id) + '/export?kind=' + encodeURIComponent(kind),
        { headers: state.token ? { 'X-Workspace-Token': state.token } : {}, cache: 'no-store' }
      );
      const headerToken = response.headers.get('X-Workspace-Token');
      if (headerToken) setToken(headerToken);
      if (!response.ok) {
        let message = '导出失败（HTTP ' + response.status + '）';
        try {
          const data = await response.json();
          if (data && data.error) message = data.error.message;
        } catch (e) { /* ignore */ }
        throw new Error(message);
      }
      const markdown = await response.text();
      const encodedName = response.headers.get('X-Filename') || '';
      let filename = 'PaperGap_export.md';
      if (encodedName) {
        try { filename = decodeURIComponent(encodedName); } catch (e) { /* ignore */ }
      }
      if (requestId !== state.exportRequest) return;
      state.exportCache[kind] = { markdown: markdown, filename: filename };
      state.exportLoading = false;
      if ($('#modal-root') && $('#modal-root').children.length) showExportModal();
    } catch (e) {
      if (requestId !== state.exportRequest) return;
      state.exportLoading = false;
      state.exportError = e.message || '导出失败，请重试。';
      if ($('#modal-root') && $('#modal-root').children.length) showExportModal();
    }
  }

  function currentExport() {
    return state.exportCache[state.exportKind] || null;
  }

  async function switchExportTab(kind) {
    if (!kind || kind === state.exportKind && state.exportCache[kind]) {
      state.exportKind = kind || state.exportKind;
      showExportModal();
      return;
    }
    state.exportKind = kind;
    if (state.exportCache[kind]) {
      state.exportLoading = false;
      state.exportError = '';
      showExportModal();
      return;
    }
    await loadExport(kind);
  }

  async function copyExport() {
    const current = currentExport();
    if (!current) return;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(current.markdown);
      } else {
        const pre = $('#export-pre');
        if (!pre) throw new Error('剪贴板不可用');
        const range = document.createRange();
        range.selectNodeContents(pre);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        document.execCommand('copy');
        selection.removeAllRanges();
      }
      toast('Markdown 已复制。', 'success');
    } catch (e) {
      toast('复制失败，请手动选中文本复制。', 'error');
    }
  }

  function downloadExport() {
    const current = currentExport();
    if (!current) return;
    const blob = new Blob([current.markdown], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = current.filename || 'PaperGap_export.md';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    toast('已开始下载 Markdown。', 'success');
  }
})();




