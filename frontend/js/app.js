import { api, ApiError, debounce, lifecycleLeaveUrl, lifecycleStreamUrl } from './api.js';
import { Units, fmtNumber } from './units.js';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

let META = null;
let U = null;
const panels = {};
let currentPanel = 'state';

/* 状态参数显示定义（仅界面文案与量纲，不含任何工程公式或换算系数） */
const PARAM = {
  t: { label: '干球温度 t', quantity: 'temperature', unit: 'C' },
  tw: { label: '湿球温度 tw', quantity: 'temperature', unit: 'C' },
  tdp: { label: '露点温度 tdp', quantity: 'temperature', unit: 'C' },
  rh: { label: '相对湿度 φ', quantity: 'percent', unit: '%' },
  w: { label: '含湿量 d', quantity: 'humidity_ratio', unit: 'g/kg' },
  h: { label: '比焓 h', quantity: 'energy_specific', unit: 'kJ/kg' },
  pv: { label: '水蒸气分压力 pv', quantity: 'pressure', unit: 'kPa' },
  p: { label: '压力 P', quantity: 'pressure', unit: 'kPa' },
  x: { label: '干度 x', quantity: 'fraction', unit: '-' },
  s: { label: '比熵 s', quantity: 'entropy_specific', unit: 'kJ/(kg·K)' },
};

const PHASE_CN = { moist_air: '湿空气', air: '干空气', refrigerant: '制冷剂', water: '水', steam: '水蒸气' };

/* 干空气为单一气体，温度不带湿空气的“干球”措辞 */
const AIR_PARAM = { ...PARAM, t: { ...PARAM.t, label: '温度 T' } };

/* ---------------- 基础工具 ---------------- */

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function badge(text, kind = '', title = '') {
  const b = el('span', `badge ${kind}`.trim(), text);
  if (title) b.title = title;
  return b;
}

function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { t.hidden = true; }, 1800);
}

function showError(node, err) {
  node.innerHTML = '';
  node.classList.add('show');
  node.append(document.createTextNode(err.message || String(err)));
  const code = el('span', 'err-code', err.code || '');
  node.append(code);
  if (err.detail && typeof err.detail === 'object') {
    const d = el('div', 'err-code', JSON.stringify(err.detail));
    node.append(d);
  }
}

function clearError(node) {
  node.classList.remove('show');
  node.innerHTML = '';
}

function fillUnits(select, quantity, preferred) {
  if (!select || !U.has(quantity)) return;
  select.innerHTML = '';
  select.dataset.quantity = quantity;
  for (const u of U.list(quantity)) {
    const opt = el('option', null, u.symbol || u.unit);
    opt.value = u.unit;
    opt.title = u.note || '';
    select.append(opt);
  }
  const want = preferred && U.unit(quantity, preferred) ? preferred : U.display(quantity);
  select.value = want;
}

function buildParamField(key, opts = {}) {
  const def = (opts.labels || PARAM)[key];
  const wrap = el('label', 'field');
  wrap.append(el('span', null, def?.label || key));
  const box = el('span', 'input-unit');
  const input = el('input');
  input.type = 'number';
  input.step = 'any';
  input.placeholder = opts.placeholder || '';
  input.dataset.key = key;
  box.append(input);
  if (def && U.has(def.quantity)) {
    const select = el('select');
    select.dataset.unitFor = key;
    fillUnits(select, def.quantity, def.unit);
    box.append(select);
  }
  wrap.append(box);
  return wrap;
}

function readParam(fieldWrap) {
  const input = $('input', fieldWrap);
  const select = $('select', fieldWrap);
  if (!input || input.value.trim() === '') return null;
  const num = Number(input.value);
  if (!Number.isFinite(num)) return null;
  const quantity = select?.dataset.quantity;
  if (!quantity) return num;
  return U.toSI(num, quantity, select.value);
}

function setExport(bar, data) {
  bar.innerHTML = '';
  if (!data) return;
  const copy = el('button', 'btn', '复制结果');
  copy.type = 'button';
  copy.addEventListener('click', async () => {
    const text = [`${data.title}（${new Date().toLocaleString()}）`, ...data.rows.map((r) => `${r[0]}：${r[1]} ${r[2] || ''}`.trim())].join('\n');
    try {
      await navigator.clipboard.writeText(text);
      toast('已复制到剪贴板');
    } catch {
      const ta = el('textarea');
      ta.value = text;
      document.body.append(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
      toast('已复制到剪贴板');
    }
  });
  bar.append(copy);

  const csv = el('button', 'btn', '导出 CSV');
  csv.type = 'button';
  csv.addEventListener('click', () => {
    const lines = [['项目', '数值', '单位'], ...data.rows];
    const text = '\uFEFF' + lines.map((r) => r.map((c) => `"${String(c ?? '').replace(/"/g, '""')}"`).join(',')).join('\r\n');
    const blob = new Blob([text], { type: 'text/csv;charset=utf-8' });
    const a = el('a');
    a.href = URL.createObjectURL(blob);
    a.download = `${data.title}-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  bar.append(csv);
}

/* ---------------- 结果渲染 ---------------- */

function renderCards(node, items) {
  const grid = el('div', 'cards');
  for (const item of items) {
    if ((item.v === null || item.v === undefined) && item.text === undefined) continue;
    const card = el('div', `card${item.emphasis ? ' emphasis' : ''}`);
    card.append(el('div', 'k', item.label));
    const vline = el('div', 'v');
    let text;
    let unit = '';
    if (item.text !== undefined) {
      text = item.text;
    } else if (item.quantity && U.has(item.quantity)) {
      const shown = U.show(item.v, item.quantity);
      text = shown.text;
      unit = shown.unit;
    } else {
      text = fmtNumber(item.v);
      unit = item.unit || '';
    }
    vline.append(document.createTextNode(text));
    if (unit && unit !== '-') vline.append(el('span', 'u', unit));
    card.append(vline);
    grid.append(card);
  }
  node.append(grid);
}

function renderTable(node, headers, rows, note) {
  if (note) node.append(el('p', 'hint', note));
  const wrap = el('div', 'table-wrap');
  const table = el('table');
  const thead = el('thead');
  const tr = el('tr');
  for (const h of headers) tr.append(el('th', null, h));
  thead.append(tr);
  table.append(thead);
  const tbody = el('tbody');
  for (const row of rows) {
    const r = el('tr');
    for (const cell of row) r.append(el('td', null, cell));
    tbody.append(r);
  }
  table.append(tbody);
  wrap.append(table);
  node.append(wrap);
}

function renderResult(container, {
  mediumLabel, phase, reference, source, warnings = [], items = [], table = null, note = '',
}) {
  container.innerHTML = '';
  const heading = el('div', 'results-heading');
  heading.append(el('div', 'results-title', '计算结果'));
  heading.append(el('span', 'results-status', '已按当前输入更新'));
  container.append(heading);
  const head = el('div', 'result-head');
  if (mediumLabel) head.append(badge(mediumLabel));
  if (phase) head.append(badge(phase, 'ref'));
  if (reference) head.append(badge(`基准：${reference.name}`, 'ref', reference.description || ''));
  if (source) head.append(badge('来源', 'src', source));
  if (head.childNodes.length) container.append(head);

  if (warnings?.length) {
    for (const w of warnings) container.append(el('div', 'notice', w));
  }
  if (note) container.append(el('p', 'hint', note));
  if (items.length) renderCards(container, items);
  if (table) renderTable(container, table.headers, table.rows, table.note);
}

function baseRows(items) {
  const rows = [];
  for (const item of items) {
    if ((item.v === null || item.v === undefined) && item.text === undefined) continue;
    let value;
    let unit = '';
    if (item.text !== undefined) {
      value = item.text;
    } else if (item.quantity && U.has(item.quantity)) {
      const shown = U.show(item.v, item.quantity);
      value = shown.text;
      unit = shown.unit;
    } else {
      value = fmtNumber(item.v);
      unit = item.unit || '';
    }
    rows.push([item.label, value, unit === '-' ? '' : unit]);
  }
  return rows;
}

/* ---------------- 面板路由 ---------------- */

function switchPanel(name) {
  currentPanel = name;
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.panel === name));
  $$('.panel').forEach((p) => p.classList.toggle('active', p.id === `panel-${name}`));
  const panel = panels[name];
  if (panel?.refresh) {
    try { panel.refresh(); } catch (err) { console.error(err); }
  }
  window.scrollTo({ top: 0 });
}

function registerPanel(name, controller) {
  panels[name] = controller;
}

/* ---------------- 状态点 ---------------- */

function initStatePanel() {
  const section = $('#panel-state');
  const mediaBox = $('#state-media');
  const pairBox = $('#state-pair-select');
  const fieldsBox = $('#state-fields');
  const errors = $('#state-errors');
  const results = $('#state-results');
  const exportBar = $('#state-export');
  const fluidWrap = $('#state-fluid-wrap');
  const fluidSelect = $('#state-fluid');
  const refWrap = $('#state-ref-wrap');
  const refSelect = $('#state-reference');

  const st = { medium: 'moist_air', pair: null };
  let last = null;

  for (const m of META.media) {
    const b = el('button', 'seg', m.label);
    b.type = 'button';
    b.dataset.medium = m.medium;
    b.addEventListener('click', () => {
      st.medium = m.medium;
      st.pair = null;
      syncMedium();
    });
    mediaBox.append(b);
  }

  for (const f of META.fluids) {
    const o = el('option', null, f.name);
    o.value = f.fluid;
    fluidSelect.append(o);
  }
  fluidSelect.value = 'R134a';

  for (const r of META.reference_states) {
    const o = el('option', null, r.name);
    o.value = r.name;
    o.title = r.description;
    refSelect.append(o);
  }
  refSelect.value = 'IIR';

  function mediaDef() {
    return META.media.find((m) => m.medium === st.medium);
  }

  function paramLabels() {
    return st.medium === 'air' ? AIR_PARAM : PARAM;
  }

  /* 按介质覆盖的默认输入值：干空气为常压工况，压力取标准大气压
     （/meta defaults，按字段当前单位换算，前端不写工程常数） */
  const DEFAULTS_BY_MEDIUM = {
    air: {
      p: (unit) => Number(U.fromSI(META.defaults.p_atm_pa, 'pressure', unit).toPrecision(7)),
      h: () => 50,
      s: () => 0.1,
    },
  };

  pairBox.addEventListener('change', () => {
    st.pair = pairBox.value.split(',');
    syncPair();
  });

  function syncMedium() {
    $$('.seg', mediaBox).forEach((b) => b.classList.toggle('active', b.dataset.medium === st.medium));
    const def = mediaDef();
    const labels = paramLabels();
    fluidWrap.hidden = st.medium !== 'refrigerant';
    refWrap.hidden = st.medium !== 'refrigerant';
    pairBox.innerHTML = '';
    for (const pair of def.pairs) {
      const option = el('option', null, pair.map((k) => labels[k]?.label.split(' ')[0] || k).join(' + '));
      option.value = pair.join(',');
      pairBox.append(option);
    }
    if (!st.pair || !def.pairs.some((p) => p.join(',') === st.pair.join(','))) {
      st.pair = def.pairs[0];
    }
    syncPair();
  }

  function syncPair() {
    pairBox.value = st.pair.join(',');
    fieldsBox.innerHTML = '';
    const labels = paramLabels();
    for (const key of st.pair) {
      fieldsBox.append(buildParamField(key, { labels }));
    }
    // 默认值：方便第一次打开即可看到结果
    const defaults = { t: 20, rh: 50, p: 1000, x: 0.5, h: 400, s: 1.8, tw: 15, tdp: 10, w: 8, pv: 1.5 };
    for (const wrap of $$('.field', fieldsBox)) {
      const input = $('input', wrap);
      const key = input.dataset.key;
      const select = $('select', wrap);
      const override = DEFAULTS_BY_MEDIUM[st.medium]?.[key];
      if (override) input.value = String(override(select?.value));
      else if (defaults[key] !== undefined) input.value = String(defaults[key]);
      if (select) {
        if (key === 'x') select.style.display = 'none';
        if (key === 'rh') select.style.display = 'none';
      }
    }
    refresh();
  }

  function gather() {
    const values = {};
    for (const wrap of $$('.field', fieldsBox)) {
      const input = $('input', wrap);
      const val = readParam(wrap);
      if (val === null) return null;
      values[input.dataset.key] = val;
    }
    // 温度类默认以 ℃ 输入，若用户改选 K 也由单位表换算，无需特殊处理
    return values;
  }

  async function refresh() {
    const values = gather();
    if (!values) return;
    const body = {
      medium: st.medium,
      pair: st.pair,
      values,
      reference: refSelect.value,
      p_atm_pa: META.defaults.p_atm_pa,
    };
    if (st.medium === 'refrigerant') body.fluid = fluidSelect.value;
    try {
      const res = await api.post('/state/point', body);
      last = res;
      clearError(errors);
      renderState(res);
    } catch (err) {
      showError(errors, err);
    }
  }

  function renderState(res) {
    const items = [];
    if (res.medium === 'refrigerant') {
      items.push(
        { label: '压力 P', v: res.p_pa, quantity: 'pressure', emphasis: true },
        { label: '温度 T', v: res.t_k, quantity: 'temperature', emphasis: true },
        { label: '干度 x', v: res.x, quantity: 'fraction' },
        { label: '比容 v', v: res.v_m3kg, unit: 'm³/kg' },
        { label: '密度 ρ', v: res.rho_kgm3, quantity: 'density' },
        { label: '比焓 h', v: res.h_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '比熵 s', v: res.s_jkgk, quantity: 'entropy_specific' },
        { label: '定压比热 cp', v: res.cp_jkgk, quantity: 'entropy_specific' },
      );
    } else if (res.medium === 'air') {
      items.push(
        { label: '压力 P', v: res.p_pa, quantity: 'pressure', emphasis: true },
        { label: '温度 T', v: res.t_k, quantity: 'temperature', emphasis: true },
        { label: '密度 ρ', v: res.rho_kgm3, quantity: 'density', emphasis: true },
        { label: '比容 v', v: res.v_m3kg, unit: 'm³/kg' },
        { label: '比焓 h', v: res.h_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '比熵 s', v: res.s_jkgk, quantity: 'entropy_specific' },
        { label: '定压比热 cp', v: res.cp_jkgk, quantity: 'entropy_specific' },
        { label: '定容比热 cv', v: res.cv_jkgk, quantity: 'entropy_specific' },
        { label: '绝热指数 κ', v: res.gamma, unit: '-' },
        { label: '动力粘度 μ', v: res.mu_pas, quantity: 'dynamic_viscosity' },
        { label: '运动粘度 ν', v: res.nu_m2s, quantity: 'kinematic_viscosity' },
        { label: '导热系数 λ', v: res.lambda_wmk, quantity: 'thermal_conductivity' },
        { label: '普朗特数 Pr', v: res.pr, unit: '-' },
      );
    } else if (res.medium === 'steam' || res.medium === 'water') {
      items.push(
        { label: '压力 P', v: res.p_pa, quantity: 'pressure', emphasis: true },
        { label: '温度 T', v: res.t_k, quantity: 'temperature', emphasis: true },
        { label: '干度 x', v: res.x, quantity: 'fraction' },
        { label: '饱和温度', v: res.t_sat_k, quantity: 'temperature' },
        { label: '比容 v', v: res.v_m3kg, unit: 'm³/kg' },
        { label: '密度 ρ', v: res.rho_kgm3, quantity: 'density' },
        { label: '比焓 h', v: res.h_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '比熵 s', v: res.s_jkgk, quantity: 'entropy_specific' },
        { label: '定压比热 cp', v: res.cp_jkgk, quantity: 'entropy_specific' },
      );
    } else {
      items.push(
        { label: '干球温度 t', v: res.t_k, quantity: 'temperature', emphasis: true },
        { label: '湿球温度 tw', v: res.tw_k, quantity: 'temperature', emphasis: true },
        { label: '露点温度 tdp', v: res.tdp_k, quantity: 'temperature' },
        { label: '相对湿度 φ', v: res.rh_pct, quantity: 'percent', emphasis: true },
        { label: '含湿量 d', v: res.w_kgkg, quantity: 'humidity_ratio', emphasis: true },
        { label: '比焓 h', v: res.h_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '水蒸气分压力 pv', v: res.pv_pa, quantity: 'pressure' },
        { label: '饱和水蒸气分压力 ps', v: res.ps_pa, quantity: 'pressure' },
        { label: '比容 v', v: res.v_m3kg, unit: 'm³/kg' },
        { label: '密度 ρ', v: res.rho_kgm3, quantity: 'density' },
        { label: '饱和含湿量', v: res.ws_kgkg, quantity: 'humidity_ratio' },
        { label: '饱和度', v: res.degree_of_saturation_pct, quantity: 'percent' },
      );
    }
    renderResult(results, {
      mediumLabel: PHASE_CN[res.medium] || res.medium,
      phase: res.phase,
      reference: res.reference,
      source: res.source,
      warnings: res.warnings || [],
      items,
    });
    setExport(exportBar, { title: '状态点计算', rows: baseRows(items) });
  }

  section.addEventListener('input', debounce(refresh, 250));
  section.addEventListener('change', (e) => {
    if (e.target.matches('select')) refresh();
  });
  section.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.matches('input')) refresh();
  });

  registerPanel('state', { refresh, syncMedium, st });
  return { syncMedium };
}

/* ---------------- 风系统 ---------------- */

function initDuctPanel() {
  const section = $('#panel-duct');
  const errors = $('#duct-errors');
  const fricErrors = $('#fric-errors');
  const segErrors = $('#seg-errors');
  const results = $('#duct-results');
  const fricResults = $('#fric-results');
  const segResults = $('#seg-results');
  const exportBar = $('#duct-export');
  const fricExport = $('#fric-export');
  const segExport = $('#seg-export');

  fillUnits($('#duct-q-unit'), 'flow_volume');
  fillUnits($('#duct-v-unit'), 'velocity');
  fillUnits($('#duct-rm-unit'), 'resistance_per_length');
  fillUnits($('#fric-q-unit'), 'flow_volume');
  fillUnits($('#fric-v-unit'), 'velocity');
  fillUnits($('#fric-d-unit'), 'length');
  fillUnits($('#fric-rm-unit'), 'resistance_per_length');
  fillUnits($('#fric-a-unit'), 'length');
  fillUnits($('#fric-b-unit'), 'length');
  fillUnits($('#seg-q-unit'), 'flow_volume');
  fillUnits($('#seg-v-unit'), 'velocity');
  fillUnits($('#seg-d-unit'), 'length');
  fillUnits($('#seg-a-unit'), 'length');
  fillUnits($('#seg-b-unit'), 'length');
  fillUnits($('#seg-l-unit'), 'length', 'm');
  for (const id of ['duct', 'fric', 'seg']) {
    fillUnits($(`#${id}-t-unit`), 'temperature');
    fillUnits($(`#${id}-p-unit`), 'pressure');
    fillUnits($(`#${id}-k-unit`), 'length');
    $(`#${id}-t`).value = String(U.fromSI(META.defaults.duct_air_t_k, 'temperature', $(`#${id}-t-unit`).value));
    $(`#${id}-p`).value = String(U.fromSI(META.defaults.p_atm_pa, 'pressure', $(`#${id}-p-unit`).value));
  }

  for (const mat of META.duct.materials) {
    for (const id of ['#duct-material', '#fric-material', '#seg-material']) {
      const o = el('option', null, mat);
      o.value = mat;
      $(id).append(o);
    }
  }
  $('#duct-material').value = META.duct.materials[0] || '镀锌钢板';
  $('#fric-material').value = META.duct.materials[0] || '镀锌钢板';
  $('#seg-material').value = META.duct.materials[0] || '镀锌钢板';

  const ductMode = { mode: 'size' };
  $$('#duct-mode .seg').forEach((b) => b.addEventListener('click', () => {
    ductMode.mode = b.dataset.mode;
    $$('#duct-mode .seg').forEach((x) => x.classList.toggle('active', x === b));
    $('#duct-size-pane').hidden = ductMode.mode !== 'size';
    $('#duct-friction-pane').hidden = ductMode.mode !== 'friction';
    $('#duct-segment-pane').hidden = ductMode.mode !== 'segment';
    refresh();
  }));

  $('#duct-basis').addEventListener('change', () => {
    const basis = $('#duct-basis').value;
    $('#duct-v-wrap').hidden = basis !== 'v';
    $('#duct-rm-wrap').hidden = basis !== 'rm';
    refresh();
  });

  $('#fric-shape').addEventListener('change', () => {
    const rect = $('#fric-shape').value === 'rect';
    $('#fric-a-wrap').hidden = !rect;
    $('#fric-b-wrap').hidden = !rect;
    refresh();
  });

  $('#seg-shape').addEventListener('change', () => {
    const rect = $('#seg-shape').value === 'rect';
    $('#seg-d-wrap').hidden = rect;
    $('#seg-a-wrap').hidden = !rect;
    $('#seg-b-wrap').hidden = !rect;
    refresh();
  });

  function numValue(id, unitId, quantity) {
    const input = $(id);
    if (!input || input.value.trim() === '') return null;
    const val = Number(input.value);
    if (!Number.isFinite(val)) return null;
    return U.toSI(val, quantity, $(unitId).value);
  }

  function airContext(prefix) {
    const t = numValue(`#${prefix}-t`, `#${prefix}-t-unit`, 'temperature');
    const p = numValue(`#${prefix}-p`, `#${prefix}-p-unit`, 'pressure');
    const k = numValue(`#${prefix}-k`, `#${prefix}-k-unit`, 'length');
    return {
      t_k: t === null ? undefined : t,
      p_pa: p === null ? undefined : p,
      roughness_mm: k === null ? undefined : U.fromSI(k, 'length', 'mm'),
    };
  }

  async function refreshSize() {
    const q = numValue('#duct-q', '#duct-q-unit', 'flow_volume');
    const basis = $('#duct-basis').value;
    const v = basis === 'v' ? numValue('#duct-v', '#duct-v-unit', 'velocity') : null;
    const rm = basis === 'rm' ? numValue('#duct-rm', '#duct-rm-unit', 'resistance_per_length') : null;
    if (q === null || (basis === 'v' && v === null) || (basis === 'rm' && rm === null)) return;
    try {
      const res = await api.post('/duct/size', {
        q_m3s: q,
        shape: $('#duct-shape').value,
        v_mps: v ?? undefined,
        rm_pam: rm ?? undefined,
        snap: $('#duct-snap').value,
        material: $('#duct-material').value,
        pressure_class: $('#duct-pressure').value,
        ...airContext('duct'),
      });
      clearError(errors);
      renderSize(res);
    } catch (err) {
      showError(errors, err);
    }
  }

  function renderSize(res) {
    const s = res.selected;
    const items = [
      { label: '选定规格', text: s.label, emphasis: true },
      { label: '实际风速 v', v: s.v_mps, quantity: 'velocity', emphasis: true },
      { label: '比摩阻 Rm', v: s.rm_pam, quantity: 'resistance_per_length', emphasis: true },
      { label: '壁厚', v: s.wall_thickness_mm, unit: 'mm' },
      { label: '长宽比', v: s.aspect_ratio },
      { label: '当量直径 Dv', v: s.d_m, quantity: 'length' },
      { label: '截面积', v: s.area_m2, unit: 'm²' },
      { label: '雷诺数 Re', v: s.re },
      { label: '沿程阻力系数 λ', v: s.lambda },
    ];
    const rows = res.candidates.map((c) => [
      c.label,
      U.show(c.v_mps, 'velocity').text,
      U.show(c.rm_pam, 'resistance_per_length').text,
      fmtNumber(c.area_m2),
    ]);
    renderResult(results, {
      mediumLabel: res.shape === 'round' ? '圆形风管' : '矩形风管',
      phase: res.settings?.pressure_class ? `压力等级：${{ low: '低压', medium: '中压', high: '高压' }[res.settings.pressure_class] || res.settings.pressure_class}` : '',
      source: res.source,
      warnings: res.warnings || [],
      items,
      table: {
        headers: ['候选规格', `风速 v（${U.symbol('velocity')}）`, `比摩阻 Rm（${U.symbol('resistance_per_length')}）`, '截面积 m²'],
        rows,
        note: '前后候选。规格与壁厚为 GB 50243 常用系列，待与规范原文核对。',
      },
    });
    setExport(exportBar, {
      title: '风管选型',
      rows: [
        ...baseRows(items),
        ...res.candidates.map((c) => [`候选 ${c.label}`, U.show(c.v_mps, 'velocity').text, `m/s；Rm ${U.show(c.rm_pam, 'resistance_per_length').text} ${U.symbol('resistance_per_length')}`]),
      ],
    });
  }

  async function refreshFriction() {
    const shape = $('#fric-shape').value;
    const q = numValue('#fric-q', '#fric-q-unit', 'flow_volume');
    const v = numValue('#fric-v', '#fric-v-unit', 'velocity');
    const d = numValue('#fric-d', '#fric-d-unit', 'length');
    const rm = numValue('#fric-rm', '#fric-rm-unit', 'resistance_per_length');
    const a = numValue('#fric-a', '#fric-a-unit', 'length');
    const b = numValue('#fric-b', '#fric-b-unit', 'length');
    if (shape === 'rect') {
      if (a === null || b === null) return;
      if (q === null && v === null && rm === null) return;
    } else if ([q, v, d, rm].filter((x) => x !== null).length < 2) {
      return;
    }
    try {
      const res = await api.post('/duct/friction', {
        shape, q_m3s: q ?? undefined, v_mps: v ?? undefined, d_m: d ?? undefined,
        rm_pam: rm ?? undefined, a_m: a ?? undefined, b_m: b ?? undefined,
        material: $('#fric-material').value,
        ...airContext('fric'),
      });
      clearError(fricErrors);
      renderFriction(res);
    } catch (err) {
      showError(fricErrors, err);
    }
  }

  function renderFriction(res) {
    const items = [
      { label: '风量 Q', v: res.q_m3s, quantity: 'flow_volume', emphasis: true },
      { label: '风速 v', v: res.v_mps, quantity: 'velocity', emphasis: true },
      { label: '管径 d / Dv', v: res.d_m, quantity: 'length', emphasis: true },
      { label: '比摩阻 Rm', v: res.rm_pam, quantity: 'resistance_per_length', emphasis: true },
      { label: '雷诺数 Re', v: res.re },
      { label: '沿程阻力系数 λ', v: res.lambda },
      { label: '截面积', v: res.area_m2, unit: 'm²' },
    ];
    if (res.shape === 'rect') {
      items.push({ label: '流量当量直径 DL', v: res.dl_m, quantity: 'length' });
    }
    renderResult(fricResults, {
      mediumLabel: res.shape === 'round' ? '圆形风管' : '矩形风管',
      source: res.source,
      items,
      note: res.shape === 'rect' ? '矩形管阻力按流速当量直径 Dv 计算；DL 仅用于流量换算。' : '',
    });
    setExport(fricExport, { title: '风管比摩阻', rows: baseRows(items) });
  }

  async function refreshSegment() {
    const shape = $('#seg-shape').value;
    const q = numValue('#seg-q', '#seg-q-unit', 'flow_volume');
    const v = numValue('#seg-v', '#seg-v-unit', 'velocity');
    const l = numValue('#seg-l', '#seg-l-unit', 'length');
    const d = numValue('#seg-d', '#seg-d-unit', 'length');
    const a = numValue('#seg-a', '#seg-a-unit', 'length');
    const b = numValue('#seg-b', '#seg-b-unit', 'length');
    if (l === null) return;
    if (q === null && v === null) return;
    if (shape === 'rect') {
      if (a === null || b === null) return;
    } else if (d === null) {
      return;
    }
    try {
      const res = await api.post('/duct/segment', {
        shape, q_m3s: q ?? undefined, v_mps: v ?? undefined, d_m: d ?? undefined,
        a_m: a ?? undefined, b_m: b ?? undefined, length_m: l,
        material: $('#seg-material').value,
        ...airContext('seg'),
      });
      clearError(segErrors);
      renderSegment(res);
    } catch (err) {
      showError(segErrors, err);
    }
  }

  function renderSegment(res) {
    const items = [
      { label: '风量 Q', v: res.q_m3s, quantity: 'flow_volume', emphasis: true },
      { label: '风速 v', v: res.v_mps, quantity: 'velocity', emphasis: true },
      { label: '管径 d / Dv', v: res.d_m, quantity: 'length', emphasis: true },
      { label: '比摩阻 Rm', v: res.rm_pam, quantity: 'resistance_per_length' },
      { label: '管段长度 L', v: res.length_m, quantity: 'length' },
      { label: '沿程阻力 ΔPy', v: res.friction_pa, unit: 'Pa', emphasis: true },
      { label: '雷诺数 Re', v: res.re },
      { label: '沿程阻力系数 λ', v: res.lambda },
      { label: '截面积', v: res.area_m2, unit: 'm²' },
    ];
    if (res.shape === 'rect') {
      items.push({ label: '流量当量直径 DL', v: res.dl_m, quantity: 'length' });
    }
    renderResult(segResults, {
      mediumLabel: res.shape === 'round' ? '圆形风管' : '矩形风管',
      source: res.source,
      warnings: res.warnings || [],
      items,
      note: res.shape === 'rect' ? '矩形管阻力按流速当量直径 Dv 计算；DL 仅用于流量换算。' : '',
    });
    setExport(segExport, { title: '风管沿程阻力', rows: baseRows(items) });
  }

  function refresh() {
    if (ductMode.mode === 'size') refreshSize();
    else if (ductMode.mode === 'friction') refreshFriction();
    else refreshSegment();
  }

  section.addEventListener('input', debounce(refresh, 250));
  section.addEventListener('change', (e) => { if (e.target.matches('select')) refresh(); });
  section.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input')) refresh(); });

  registerPanel('duct', { refresh });
}

/* ---------------- 水系统 ---------------- */

function initWaterPanel() {
  const section = $('#panel-water');
  fillUnits($('#wf-q-unit'), 'power');
  fillUnits($('#wf-g-unit'), 'flow_volume');
  fillUnits($('#wf-dt-unit'), 'temperature_difference');
  fillUnits($('#wf-t-unit'), 'temperature');
  fillUnits($('#wp-q-unit'), 'flow_volume');
  fillUnits($('#wp-v-unit'), 'velocity');
  fillUnits($('#wp-rm-unit'), 'resistance_per_length');

  const materialSelect = $('#wp-material');
  for (const m of META.pipes.materials) {
    const o = el('option', null, m);
    o.value = m;
    materialSelect.append(o);
  }
  materialSelect.value = META.pipes.materials[0] || '焊接钢管';

  const errors = $('#wf-errors');
  const pipeErrors = $('#wp-errors');
  const results = $('#wf-results');
  const pipeResults = $('#wp-results');
  const exportBar = $('#wf-export');
  const pipeExport = $('#wp-export');

  const mode = { mode: 'flow' };
  $$('#water-mode .seg').forEach((b) => b.addEventListener('click', () => {
    mode.mode = b.dataset.mode;
    $$('#water-mode .seg').forEach((x) => x.classList.toggle('active', x === b));
    $('#water-flow-pane').hidden = mode.mode !== 'flow';
    $('#water-pipe-pane').hidden = mode.mode !== 'pipe';
    refresh();
  }));

  $('#wp-basis').addEventListener('change', () => {
    const basis = $('#wp-basis').value;
    $('#wp-v-wrap').hidden = basis !== 'v';
    $('#wp-rm-wrap').hidden = basis !== 'rm';
    refresh();
  });

  function numValue(id, unitId, quantity) {
    const input = $(id);
    if (!input || input.value.trim() === '') return null;
    const val = Number(input.value);
    if (!Number.isFinite(val)) return null;
    return U.toSI(val, quantity, $(unitId).value);
  }

  async function refreshFlow() {
    const q = numValue('#wf-q', '#wf-q-unit', 'power');
    const g = numValue('#wf-g', '#wf-g-unit', 'flow_volume');
    const dt = numValue('#wf-dt', '#wf-dt-unit', 'temperature_difference');
    const t = numValue('#wf-t', '#wf-t-unit', 'temperature');
    if ([q, g, dt].filter((x) => x !== null).length !== 2) return;
    try {
      const res = await api.post('/water/flow', {
        q_kw: q === null ? undefined : q / 1000,
        g_m3h: g === null ? undefined : g * 3600,
        dt_k: dt ?? undefined,
        t_mean_k: t === null ? undefined : t,
        usage: $('#wf-usage').value,
      });
      clearError(errors);
      const items = [
        { label: '冷热量 Q', v: res.q_kw * 1000, quantity: 'power', emphasis: true },
        { label: '水流量 G', v: res.g_m3h / 3600, quantity: 'flow_volume', emphasis: true },
        { label: '温差 Δt', v: res.dt_k, quantity: 'temperature_difference', emphasis: true },
        { label: '质量流量', v: res.mass_flow_kgh / 3600, quantity: 'mass_flow' },
        { label: '平均水温', v: res.t_mean_k, quantity: 'temperature' },
        { label: '密度 ρ', v: res.water.rho_kgm3, quantity: 'density' },
        { label: '比热 cp', v: res.water.cp_jkgk, quantity: 'entropy_specific' },
        { label: '工程近似值', v: res.q_approx_kw * 1000, quantity: 'power' },
        { label: '近似偏差', v: res.approx_error_pct, unit: '%' },
      ];
      renderResult(results, {
        mediumLabel: '水系统',
        source: res.source,
        items,
        note: res.formula,
      });
      setExport(exportBar, { title: '冷热量—流量换算', rows: baseRows(items) });
    } catch (err) {
      showError(errors, err);
    }
  }

  async function refreshPipe() {
    const q = numValue('#wp-q', '#wp-q-unit', 'flow_volume');
    if (q === null) return;
    const basis = $('#wp-basis').value;
    const v = basis === 'v' ? numValue('#wp-v', '#wp-v-unit', 'velocity') : null;
    const rm = basis === 'rm' ? numValue('#wp-rm', '#wp-rm-unit', 'resistance_per_length') : null;
    if ((basis === 'v' && v === null) || (basis === 'rm' && rm === null)) return;
    try {
      const res = await api.post('/water/pipe', {
        q_m3s: q,
        material: materialSelect.value,
        v_mps: v ?? undefined,
        rm_pam: rm ?? undefined,
        usage: $('#wp-usage').value,
        snap: $('#wp-snap').value,
      });
      clearError(pipeErrors);
      const s = res.selected;
      const items = [
        { label: '选定管径', text: s.label, emphasis: true },
        { label: '实际流速 v', v: s.v_mps, quantity: 'velocity', emphasis: true },
        { label: '比摩阻 Rm', v: s.rm_pam, quantity: 'resistance_per_length', emphasis: true },
        { label: '内径', v: s.id_m, quantity: 'length' },
        { label: '外径', v: s.od_mm / 1000, quantity: 'length' },
        { label: '壁厚', v: s.wall_mm, unit: 'mm' },
        { label: '雷诺数 Re', v: s.re },
        { label: '沿程阻力系数 λ', v: s.lambda },
      ];
      const rows = res.candidates.map((c) => [
        c.label,
        U.show(c.v_mps, 'velocity').text,
        U.show(c.rm_pam, 'resistance_per_length').text,
      ]);
      renderResult(pipeResults, {
        mediumLabel: s.material,
        source: res.source,
        warnings: res.warnings || [],
        items,
        table: {
          headers: ['候选管径', `流速 v（${U.symbol('velocity')}）`, `比摩阻 Rm（${U.symbol('resistance_per_length')}）`],
          rows,
        },
      });
      setExport(pipeExport, { title: '水管选型', rows: baseRows(items) });
    } catch (err) {
      showError(pipeErrors, err);
    }
  }

  function refresh() {
    if (mode.mode === 'flow') refreshFlow();
    else refreshPipe();
  }

  section.addEventListener('input', debounce(refresh, 250));
  section.addEventListener('change', (e) => { if (e.target.matches('select')) refresh(); });
  section.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input')) refresh(); });

  registerPanel('water', { refresh });
}

/* ---------------- 局部阻力 ---------------- */

function initLocalResPanel() {
  const section = $('#panel-localres');
  const errors = $('#lr-errors');
  const results = $('#lr-results');
  const exportBar = $('#lr-export');
  const actionsBar = $('#lr-actions');
  const listSection = $('#lr-list-section');
  const listBody = $('#lr-list-tbody');
  const listTotal = $('#lr-list-total');

  fillUnits($('#lr-q-unit'), 'flow_volume');
  fillUnits($('#lr-v-unit'), 'velocity');
  fillUnits($('#lr-s1-d-unit'), 'length');
  fillUnits($('#lr-s1-a-unit'), 'length');
  fillUnits($('#lr-s1-b-unit'), 'length');
  fillUnits($('#lr-s2-d-unit'), 'length');
  fillUnits($('#lr-s2-a-unit'), 'length');
  fillUnits($('#lr-s2-b-unit'), 'length');
  fillUnits($('#lr-hood-d-unit'), 'length');
  fillUnits($('#lr-hood-a-unit'), 'length');
  fillUnits($('#lr-hood-b-unit'), 'length');
  fillUnits($('#lr-t-unit'), 'temperature');
  fillUnits($('#lr-p-unit'), 'pressure');
  $('#lr-t').value = '20';
  $('#lr-p').value = String(U.fromSI(META.defaults.p_atm_pa, 'pressure', $('#lr-p-unit').value));

  // 排气罩（08K106）：目录取自 /meta 的 exhaust_hoods，前端不硬编码数据
  const hoodRows = META.exhaust_hoods || [];
  const hoodSelect = $('#lr-hood');
  for (const r of hoodRows) {
    const o = el('option', null, [r.category, r.name, r.spec].filter(Boolean).join('·'));
    o.value = r.hood_id;
    o.title = r.basis;
    hoodSelect.append(o);
  }

  // 附录5 管件（《通风工程》）：目录取自 /meta 的 duct_fittings，前端不硬编码数据。
  // 目录按 (fitting_id, spec) 聚合，fitting_id 不唯一，选项值存目录行下标；按 category 分组 optgroup
  const dfRows = META.duct_fittings || [];
  const dfSelect = $('#lr-df');
  {
    const groups = new Map();
    for (let i = 0; i < dfRows.length; i++) {
      const r = dfRows[i];
      if (!groups.has(r.category)) groups.set(r.category, []);
      groups.get(r.category).push({ i, r });
    }
    for (const [category, items] of groups) {
      const og = document.createElement('optgroup');
      og.label = category;
      for (const { i, r } of items) {
        const o = el('option', null, [r.name, r.spec].filter(Boolean).join('·'));
        o.value = String(i);
        o.title = r.basis;
        og.append(o);
      }
      dfSelect.append(og);
    }
  }

  const list = []; // 清单仅存会话内，不持久化
  let last = null;

  $$('#lr-fitting .seg').forEach((b) => b.addEventListener('click', () => {
    $$('#lr-fitting .seg').forEach((x) => x.classList.toggle('active', x === b));
    syncFitting(b.dataset.fitting);
    refresh();
  }));

  // 系数字段按构件类型显隐：σ（突缩，默认 0.62 可改）、K（渐扩/渐缩，必填无默认）、ζ+出处+基准断面（自定义）
  function syncFitting(fitting) {
    $('#lr-sigma-wrap').hidden = fitting !== 'sudden_contraction';
    $('#lr-k-wrap').hidden = fitting !== 'gradual_expansion' && fitting !== 'gradual_contraction';
    const custom = fitting === 'custom';
    $('#lr-zeta-wrap').hidden = !custom;
    $('#lr-source-wrap').hidden = !custom;
    $('#lr-ref-wrap').hidden = !custom;
    const hood = fitting === 'exhaust_hood';
    const duct = fitting === 'duct_fitting';
    $('#lr-hood-wrap').hidden = !hood;
    $('#lr-df-wrap').hidden = !duct;
    $('#lr-medium-wrap').hidden = hood || duct; // 排气罩/附录5 管件均按周围空气密度计算，介质固定 air
    if (hood || duct) $('#lr-medium').value = 'air';
    syncSections();
    syncHoodFields();
    syncDfParams();
    syncDfInfo();
  }

  // 公式构件的断面1/断面2 字段：矩形显 a/b、圆显 d；排气罩/附录5 管件不用双断面，整体隐藏
  function syncSections() {
    const tabled = ['exhaust_hood', 'duct_fitting'].includes($('#lr-fitting .seg.active')?.dataset.fitting);
    for (const s of ['s1', 's2']) {
      const rect = $(`#lr-${s}-shape`).value === 'rect';
      $(`#lr-${s}-shape-wrap`).hidden = tabled;
      $(`#lr-${s}-d-wrap`).hidden = tabled || rect;
      $(`#lr-${s}-a-wrap`).hidden = tabled || !rect;
      $(`#lr-${s}-b-wrap`).hidden = tabled || !rect;
    }
  }
  syncFitting('sudden_expansion');

  for (const s of ['s1', 's2']) {
    $(`#lr-${s}-shape`).addEventListener('change', syncSections);
  }

  $('#lr-input-mode').addEventListener('change', () => {
    const byQ = $('#lr-input-mode').value === 'q';
    $('#lr-q-wrap').hidden = !byQ;
    $('#lr-v-wrap').hidden = byQ;
    syncHoodFields();
  });

  $('#lr-hood-shape').addEventListener('change', syncHoodFields);
  $('#lr-hood').addEventListener('change', syncHoodInfo);
  dfSelect.addEventListener('change', () => { syncDfParams(); syncDfInfo(); });

  /* 排气罩/附录5 管件共用基准断面字段：v 直填（无需断面，响应 section=null）；Q 输入须给基准断面（round d / rect a,b）换算 */
  function syncHoodFields() {
    const fitting = $('#lr-fitting .seg.active')?.dataset.fitting;
    const tabled = fitting === 'exhaust_hood' || fitting === 'duct_fitting';
    const byQ = $('#lr-input-mode').value === 'q';
    const needSec = tabled && byQ;
    const rect = $('#lr-hood-shape').value === 'rect';
    $('#lr-hood-shape-wrap').hidden = !needSec;
    $('#lr-hood-d-wrap').hidden = !needSec || rect;
    $('#lr-hood-a-wrap').hidden = !needSec || !rect;
    $('#lr-hood-b-wrap').hidden = !needSec || !rect;
    $('#lr-hood-info').hidden = fitting !== 'exhaust_hood';
    $('#lr-df-info').hidden = fitting !== 'duct_fitting';
    syncHoodInfo();
    syncDfInfo();
  }

  // 只读信息行：所选罩的 ζ、动压基准、图集页码与推荐风速范围（min/max 独立，兼容单边界行）。
  // ζ 不在 /meta 目录 9 字段内（后端口径），只能取自 solve 响应或 HOOD_ZETA_MISSING 错误，前端不硬编码。
  let hoodZetaInfo = null; // { hoodId, zeta } 或 { hoodId, missing: true }

  function syncHoodInfo() {
    const info = $('#lr-hood-info');
    const r = hoodRow();
    if (!r || $('#lr-fitting .seg.active')?.dataset.fitting !== 'exhaust_hood') {
      info.hidden = true;
      info.innerHTML = '';
      return;
    }
    const parts = [];
    if (hoodZetaInfo && hoodZetaInfo.hoodId === r.hood_id) {
      parts.push(hoodZetaInfo.missing ? 'ζ 原文未录入（不可按 ζ 公式计算）' : `ζ ${fmtNumber(hoodZetaInfo.zeta)}`);
    } else {
      parts.push('ζ 待计算');
    }
    parts.push(`动压基准：${r.basis}`);
    parts.push(`图集页码：08K106 第 ${r.page} 页`);
    if (r.v_basis_min_mps !== null && r.v_basis_max_mps !== null) {
      parts.push(`推荐风速 ${fmtNumber(r.v_basis_min_mps)}~${fmtNumber(r.v_basis_max_mps)} m/s`);
    } else if (r.v_basis_min_mps !== null) {
      parts.push(`推荐风速 ≥ ${fmtNumber(r.v_basis_min_mps)} m/s`);
    } else if (r.v_basis_max_mps !== null) {
      parts.push(`推荐风速 ≤ ${fmtNumber(r.v_basis_max_mps)} m/s`);
    }
    info.textContent = parts.join(' · ');
    info.hidden = false;
  }

  function hoodRow() {
    return hoodRows.find((r) => r.hood_id === hoodSelect.value) || null;
  }

  /* 附录5 管件：目录行、参数轴 select 渲染与只读信息行（口径同排气罩，前端不硬编码数据） */
  function dfRow() {
    return dfSelect.value === '' ? null : (dfRows[Number(dfSelect.value)] || null);
  }

  // 参数轴每轴一个 select：选项取目录 params.values（升序浮点在前），显示原始数值；
  // ∞ / 区间等标签串仅展示、不可查询（后端只收 float，不插值），渲染为禁用项
  function syncDfParams() {
    const box = $('#lr-df-params');
    const r = dfRow();
    const axes = r ? r.params : [];
    box.hidden = $('#lr-fitting .seg.active')?.dataset.fitting !== 'duct_fitting' || axes.length === 0;
    box.innerHTML = '';
    for (const axis of axes) {
      const label = el('label', 'field');
      label.append(el('span', null, `参数 ${axis.name}`));
      const sel = el('select');
      sel.dataset.axis = axis.name;
      for (const v of axis.values) {
        const o = el('option', null, String(v));
        o.value = String(v);
        if (typeof v !== 'number') {
          o.disabled = true;
          o.title = '原文为 ∞ / 区间等标签，仅展示、不可查询';
        }
        sel.append(o);
      }
      label.append(sel);
      box.append(label);
    }
  }

  // 只读信息行：ζ（无参数件直接取目录；参数件取 solve 响应或 DUCT_FITTING_ZETA_MISSING，前端不硬编码）、
  // 动压基准（basis）、附录5 页码
  let dfZetaInfo = null; // { key, zeta } 或 { key, missing: true }

  function syncDfInfo() {
    const info = $('#lr-df-info');
    const r = dfRow();
    if (!r || $('#lr-fitting .seg.active')?.dataset.fitting !== 'duct_fitting') {
      info.hidden = true;
      info.innerHTML = '';
      return;
    }
    const axes = r.params || [];
    const parts = [];
    if (axes.length === 0) {
      parts.push(r.zeta === null ? 'ζ 未录入（仅可人工查图）' : `ζ ${fmtNumber(r.zeta)}`);
    } else if (dfZetaInfo && dfZetaInfo.key === dfSelect.value) {
      parts.push(dfZetaInfo.missing ? 'ζ 未录入（仅可人工查图）' : `ζ ${fmtNumber(dfZetaInfo.zeta)}`);
    } else {
      parts.push('ζ 待计算');
    }
    parts.push(`动压基准：${r.basis}`);
    parts.push(`附录5 页码：第 ${r.page} 页`);
    info.textContent = parts.join(' · ');
    info.hidden = false;
  }

  function numValue(id, unitId, quantity) {
    const input = $(id);
    if (!input || input.value.trim() === '') return null;
    const val = Number(input.value);
    if (!Number.isFinite(val)) return null;
    return U.toSI(val, quantity, $(unitId).value);
  }

  function plainValue(id) {
    const raw = $(id).value.trim();
    if (raw === '') return null;
    const n = Number(raw);
    return Number.isFinite(n) ? n : null;
  }

  // 必填项不齐时不请求，并清掉旧结果，避免清单加到过期数据
  function clearOut() {
    results.innerHTML = '';
    clearError(errors);
    last = null;
  }

  function sourceText(res) {
    return res.fitting === 'custom' ? (res.zeta_source || '用户数据，未核对') : res.source;
  }

  async function refresh() {
    const fitting = $('#lr-fitting .seg.active')?.dataset.fitting || 'sudden_expansion';
    if (fitting === 'exhaust_hood') return refreshHood();
    if (fitting === 'duct_fitting') return refreshDuct();
    const shape1 = $('#lr-s1-shape').value;
    const shape2 = $('#lr-s2-shape').value;
    const d1 = numValue('#lr-s1-d', '#lr-s1-d-unit', 'length');
    const a1 = numValue('#lr-s1-a', '#lr-s1-a-unit', 'length');
    const b1 = numValue('#lr-s1-b', '#lr-s1-b-unit', 'length');
    const d2 = numValue('#lr-s2-d', '#lr-s2-d-unit', 'length');
    const a2 = numValue('#lr-s2-a', '#lr-s2-a-unit', 'length');
    const b2 = numValue('#lr-s2-b', '#lr-s2-b-unit', 'length');
    const byQ = $('#lr-input-mode').value === 'q';
    const q = byQ ? numValue('#lr-q', '#lr-q-unit', 'flow_volume') : null;
    const v = byQ ? null : numValue('#lr-v', '#lr-v-unit', 'velocity');
    const t = numValue('#lr-t', '#lr-t-unit', 'temperature');
    const p = numValue('#lr-p', '#lr-p-unit', 'pressure');

    const dims1 = shape1 === 'rect' ? [a1, b1] : [d1];
    const dims2 = shape2 === 'rect' ? [a2, b2] : [d2];
    if (dims1.some((x) => x === null) || dims2.some((x) => x === null)) return clearOut();
    if ((q === null) === (v === null)) return clearOut(); // 恰好一个，与后端口径一致
    const gradual = fitting === 'gradual_expansion' || fitting === 'gradual_contraction';
    const sigma = fitting === 'sudden_contraction' ? plainValue('#lr-sigma') : undefined;
    const k = gradual ? plainValue('#lr-k') : undefined;
    const zeta = fitting === 'custom' ? plainValue('#lr-zeta') : undefined;
    const sourceNote = fitting === 'custom' ? $('#lr-source').value.trim() : '';
    if (gradual && k === null) return clearOut();
    if (fitting === 'custom' && (zeta === null || sourceNote === '')) return clearOut();

    try {
      const res = await api.post('/localresistance/solve', {
        fitting,
        medium: $('#lr-medium').value,
        q_m3s: q ?? undefined,
        v_mps: v ?? undefined,
        shape1, d1_m: d1 ?? undefined, a1_m: a1 ?? undefined, b1_m: b1 ?? undefined,
        shape2, d2_m: d2 ?? undefined, a2_m: a2 ?? undefined, b2_m: b2 ?? undefined,
        sigma: sigma ?? undefined,
        k: k ?? undefined,
        zeta: zeta ?? undefined,
        ref_section: fitting === 'custom' ? $('#lr-ref').value : undefined,
        source_note: fitting === 'custom' ? sourceNote : undefined,
        t_k: t === null ? undefined : t,
        p_pa: p === null ? undefined : p,
      });
      clearError(errors);
      last = res;
      renderLocal(res);
    } catch (err) {
      last = null;
      showError(errors, err);
    }
  }

  function renderLocal(res) {
    const items = [
      { label: '局部阻力 Z', v: res.loss_pa, unit: 'Pa', emphasis: true },
      { label: '阻力系数 ζ', v: res.zeta, unit: '-', emphasis: true },
      { label: '动压 ρv²/2', v: res.dynamic_pressure_pa, unit: 'Pa' },
      { label: '基准断面风速', v: res.v_ref_mps, quantity: 'velocity' },
      { label: '断面1 风速 v₁', v: res.section1.v_mps, quantity: 'velocity' },
      { label: '断面2 风速 v₂', v: res.section2.v_mps, quantity: 'velocity' },
      { label: '流量 Q', v: res.q_m3s, quantity: 'flow_volume' },
      { label: '密度 ρ', v: res.fluid.rho_kgm3, quantity: 'density' },
      { label: '动压基准断面', text: res.ref_description },
    ];
    renderResult(results, {
      mediumLabel: res.medium === 'water' ? '水' : '空气',
      phase: res.fitting_label,
      source: sourceText(res),
      warnings: res.warnings || [],
      items,
    });
    results.append(el('div', 'lr-formula', res.formula));
    results.append(el('div', 'lr-source', `来源：${sourceText(res)} · ζ 来源：${res.zeta_source}`));
    const memos = [];
    if (res.sigma_note) memos.push(res.sigma_note);
    if (res.k_note) memos.push(res.k_note);
    if (res.source_note) memos.push(`出处备注：${res.source_note}`);
    for (const m of memos) results.append(el('div', 'lr-memo', m));
    setExport(exportBar, {
      title: `局部阻力（${res.fitting_label}）`,
      rows: [...baseRows(items), ['公式', res.formula, ''], ['来源', sourceText(res), '']],
    });
  }

  /* 排气罩（08K106）：ζ/基准/页码来自图集目录行，medium 固定 air，来源标注“图集数据，08K106” */
  async function refreshHood() {
    const hoodId = hoodSelect.value;
    if (!hoodId) return clearOut();
    const byQ = $('#lr-input-mode').value === 'q';
    const q = byQ ? numValue('#lr-q', '#lr-q-unit', 'flow_volume') : null;
    const v = byQ ? null : numValue('#lr-v', '#lr-v-unit', 'velocity');
    if ((q === null) === (v === null)) return clearOut(); // 恰好一个，与后端口径一致
    let shape;
    let d;
    let a;
    let b;
    if (byQ) {
      shape = $('#lr-hood-shape').value;
      d = shape === 'round' ? numValue('#lr-hood-d', '#lr-hood-d-unit', 'length') : null;
      a = shape === 'rect' ? numValue('#lr-hood-a', '#lr-hood-a-unit', 'length') : null;
      b = shape === 'rect' ? numValue('#lr-hood-b', '#lr-hood-b-unit', 'length') : null;
      if ((shape === 'round' && d === null) || (shape === 'rect' && (a === null || b === null))) return clearOut();
    }
    const t = numValue('#lr-t', '#lr-t-unit', 'temperature');
    const p = numValue('#lr-p', '#lr-p-unit', 'pressure');
    try {
      const res = await api.post('/localresistance/solve', {
        fitting: 'exhaust_hood',
        medium: 'air',
        hood_id: hoodId,
        shape: byQ ? shape : undefined,
        d_m: byQ ? (d ?? undefined) : undefined,
        a_m: byQ ? (a ?? undefined) : undefined,
        b_m: byQ ? (b ?? undefined) : undefined,
        q_m3s: q ?? undefined,
        v_mps: v ?? undefined,
        t_k: t === null ? undefined : t,
        p_pa: p === null ? undefined : p,
      });
      clearError(errors);
      last = res;
      hoodZetaInfo = { hoodId, zeta: res.zeta };
      syncHoodInfo();
      renderHood(res);
    } catch (err) {
      last = null;
      if (err.code === 'HOOD_ZETA_MISSING') {
        hoodZetaInfo = { hoodId, missing: true };
        syncHoodInfo();
      }
      showError(errors, err);
    }
  }

  function renderHood(res) {
    const items = [
      { label: '局部阻力 Z', v: res.loss_pa, unit: 'Pa', emphasis: true },
      { label: '阻力系数 ζ', v: res.zeta, unit: '-', emphasis: true },
      { label: '动压 ρv²/2', v: res.dynamic_pressure_pa, unit: 'Pa' },
      { label: '基准断面风速 v', v: res.v_mps, quantity: 'velocity', emphasis: true },
      { label: '流量 Q', v: res.q_m3s, quantity: 'flow_volume' },
      { label: '密度 ρ', v: res.fluid.rho_kgm3, quantity: 'density' },
      { label: '推荐风速下限', v: res.v_basis_min_mps, quantity: 'velocity' },
      { label: '推荐风速上限', v: res.v_basis_max_mps, quantity: 'velocity' },
      { label: '罩型', text: [res.category, res.name, res.spec].filter(Boolean).join('·') },
      { label: '动压基准', text: res.basis },
      { label: '图集页码', text: `08K106 第 ${res.page} 页` },
    ];
    renderResult(results, {
      mediumLabel: '空气',
      phase: res.fitting_label,
      source: res.source, // “08K106《工业通风排气罩》第 X 页”
      warnings: res.warnings || [],
      items,
    });
    results.append(el('div', 'lr-formula', res.formula));
    results.append(el('div', 'lr-source', `来源：${res.source} · 图集数据，08K106`));
    setExport(exportBar, {
      title: `局部阻力（${res.fitting_label}）`,
      rows: [...baseRows(items), ['公式', res.formula, ''], ['来源', `${res.source} · 图集数据，08K106`, '']],
    });
  }

  /* 附录5 管件（《通风工程》）：ζ/基准/页码取自附录5 表列值目录，medium 固定 air，
     提交 fitting_id（+ 多规格条目的 fitting_spec）与 fitting_params，参数精确匹配不插值 */
  async function refreshDuct() {
    const r = dfRow();
    if (!r) return clearOut();
    const byQ = $('#lr-input-mode').value === 'q';
    const q = byQ ? numValue('#lr-q', '#lr-q-unit', 'flow_volume') : null;
    const v = byQ ? null : numValue('#lr-v', '#lr-v-unit', 'velocity');
    if ((q === null) === (v === null)) return clearOut(); // 恰好一个，与后端口径一致
    let shape;
    let d;
    let a;
    let b;
    if (byQ) {
      shape = $('#lr-hood-shape').value;
      d = shape === 'round' ? numValue('#lr-hood-d', '#lr-hood-d-unit', 'length') : null;
      a = shape === 'rect' ? numValue('#lr-hood-a', '#lr-hood-a-unit', 'length') : null;
      b = shape === 'rect' ? numValue('#lr-hood-b', '#lr-hood-b-unit', 'length') : null;
      if ((shape === 'round' && d === null) || (shape === 'rect' && (a === null || b === null))) return clearOut();
    }
    const fittingParams = {};
    for (const sel of $$('#lr-df-params select')) {
      const num = Number(sel.value);
      if (!Number.isFinite(num)) return clearOut(); // ∞ / 区间标签仅展示，不可查询
      fittingParams[sel.dataset.axis] = num;
    }
    const hasParams = (r.params || []).length > 0;
    if (hasParams && Object.keys(fittingParams).length !== r.params.length) return clearOut();
    const t = numValue('#lr-t', '#lr-t-unit', 'temperature');
    const p = numValue('#lr-p', '#lr-p-unit', 'pressure');
    try {
      const res = await api.post('/localresistance/solve', {
        fitting: 'duct_fitting',
        medium: 'air',
        fitting_id: r.fitting_id,
        fitting_spec: r.spec || undefined, // 多规格条目（进风/排风、No1/No2 等）后端必填
        fitting_params: hasParams ? fittingParams : undefined,
        shape: byQ ? shape : undefined,
        d_m: byQ ? (d ?? undefined) : undefined,
        a_m: byQ ? (a ?? undefined) : undefined,
        b_m: byQ ? (b ?? undefined) : undefined,
        q_m3s: q ?? undefined,
        v_mps: v ?? undefined,
        t_k: t === null ? undefined : t,
        p_pa: p === null ? undefined : p,
      });
      clearError(errors);
      last = res;
      dfZetaInfo = { key: dfSelect.value, zeta: res.zeta };
      syncDfInfo();
      renderDuct(res);
    } catch (err) {
      last = null;
      if (err.code === 'DUCT_FITTING_ZETA_MISSING') {
        dfZetaInfo = { key: dfSelect.value, missing: true };
        syncDfInfo();
      }
      showError(errors, err);
    }
  }

  function renderDuct(res) {
    const items = [
      { label: '局部阻力 Z', v: res.loss_pa, unit: 'Pa', emphasis: true },
      { label: '阻力系数 ζ', v: res.zeta, unit: '-', emphasis: true },
      { label: '动压 ρv²/2', v: res.dynamic_pressure_pa, unit: 'Pa' },
      { label: '基准断面风速 v', v: res.v_mps, quantity: 'velocity', emphasis: true },
      { label: '流量 Q', v: res.q_m3s, quantity: 'flow_volume' },
      { label: '密度 ρ', v: res.fluid.rho_kgm3, quantity: 'density' },
      ...Object.entries(res.params || {}).map(([name, pv]) => ({ label: `参数 ${name}`, v: pv.user, unit: '-' })),
      { label: '管件', text: [res.category, res.name, res.spec].filter(Boolean).join('·') },
      { label: '动压基准', text: res.basis },
      { label: '附录5 页码', text: `《通风工程》附录5 第 ${res.page} 页` },
    ];
    renderResult(results, {
      mediumLabel: '空气',
      phase: res.fitting_label,
      source: res.source, // “《通风工程》（王汉青）附录5 第 X 页”
      warnings: res.warnings || [],
      items,
    });
    results.append(el('div', 'lr-formula', res.formula));
    results.append(el('div', 'lr-source', `来源：${res.source} · ζ 来源：${res.zeta_source}`));
    setExport(exportBar, {
      title: `局部阻力（${res.fitting_label}）`,
      rows: [...baseRows(items), ['公式', res.formula, ''], ['来源', `${res.source} · ζ 来源：${res.zeta_source}`, '']],
    });
  }

  const addBtn = el('button', 'btn', '加入清单');
  addBtn.type = 'button';
  addBtn.title = '把当前计算结果累加到底部清单（仅累加 ΔP）';
  addBtn.addEventListener('click', () => {
    if (!last) {
      toast('请先完成一次计算再加入清单');
      return;
    }
    list.push({
      label: last.fitting === 'exhaust_hood'
        ? `排气罩·${[last.name, last.spec].filter(Boolean).join('·')}`
        : last.fitting === 'duct_fitting'
          ? `附录5管件·${[last.name, last.spec].filter(Boolean).join('·')}`
          : last.fitting_label,
      zeta: last.zeta,
      ref: last.ref_description
        || ((last.fitting === 'exhaust_hood' || last.fitting === 'duct_fitting') ? `基准断面（${last.basis}）` : ''),
      loss_pa: last.loss_pa,
    });
    renderList();
    toast('已加入清单');
  });
  actionsBar.append(addBtn);

  function renderList() {
    listBody.innerHTML = '';
    listSection.hidden = list.length === 0;
    let sum = 0;
    list.forEach((row, i) => {
      sum += row.loss_pa;
      const tr = el('tr');
      tr.append(el('td', null, `${i + 1}．${row.label}`));
      tr.append(el('td', null, fmtNumber(row.zeta)));
      tr.append(el('td', null, row.ref));
      tr.append(el('td', null, `${fmtNumber(row.loss_pa)} Pa`));
      const td = el('td');
      const del = el('button', 'btn small lr-del', '删除');
      del.type = 'button';
      del.addEventListener('click', () => {
        list.splice(i, 1);
        renderList();
      });
      td.append(del);
      tr.append(td);
      listBody.append(tr);
    });
    listTotal.textContent = `${fmtNumber(sum)} Pa`;
  }

  section.addEventListener('input', debounce(refresh, 250));
  section.addEventListener('change', (e) => { if (e.target.matches('select')) refresh(); });
  section.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input')) refresh(); });

  registerPanel('localres', { refresh });
}

/* ---------------- 制冷剂 ---------------- */

function initRefrigPanel() {
  const section = $('#panel-refrig');
  const fluidSelect = $('#ref-fluid');
  const refSelect = $('#ref-reference');
  for (const f of META.fluids) {
    const o = el('option', null, f.name);
    o.value = f.fluid;
    fluidSelect.append(o);
  }
  fluidSelect.value = 'R134a';
  for (const r of META.reference_states) {
    const o = el('option', null, r.name);
    o.value = r.name;
    o.title = r.description;
    refSelect.append(o);
  }
  refSelect.value = 'IIR';

  fillUnits($('#rs-value-unit'), 'temperature');
  fillUnits($('#rsup-p-unit'), 'pressure');
  fillUnits($('#rsup-t-unit'), 'temperature');
  fillUnits($('#rtwo-p-unit'), 'pressure');
  fillUnits($('#rtwo-h-unit'), 'energy_specific');

  const mode = { mode: 'sat' };
  $$('#refrig-mode .seg').forEach((b) => b.addEventListener('click', () => {
    mode.mode = b.dataset.mode;
    $$('#refrig-mode .seg').forEach((x) => x.classList.toggle('active', x === b));
    for (const m of ['sat', 'super', 'two', 'table']) {
      $(`#refrig-${m}-pane`).hidden = mode.mode !== m;
    }
    refresh();
  }));

  $('#rs-by').addEventListener('change', () => {
    fillUnits($('#rs-value-unit'), $('#rs-by').value === 'temperature' ? 'temperature' : 'pressure');
    refresh();
  });

  const twoBasis = { basis: 'x' };
  $$('#rtwo-basis .seg').forEach((b) => b.addEventListener('click', () => {
    twoBasis.basis = b.dataset.basis;
    $$('#rtwo-basis .seg').forEach((x) => x.classList.toggle('active', x === b));
    $('#rtwo-x-wrap').hidden = twoBasis.basis !== 'x';
    $('#rtwo-h-wrap').hidden = twoBasis.basis !== 'h';
    refresh();
  }));

  $('#rtab-by').addEventListener('change', () => {
    const q = $('#rtab-by').value === 'temperature' ? 'temperature' : 'pressure';
    fillUnits($('#rtab-start-unit'), q);
    fillUnits($('#rtab-end-unit'), q);
    fillUnits($('#rtab-step-unit'), q);
    refresh();
  });
  fillUnits($('#rtab-start-unit'), 'temperature');
  fillUnits($('#rtab-end-unit'), 'temperature');
  fillUnits($('#rtab-step-unit'), 'temperature');

  function numValue(id, unitId, quantity) {
    const input = $(id);
    if (!input || input.value.trim() === '') return null;
    const val = Number(input.value);
    if (!Number.isFinite(val)) return null;
    return U.toSI(val, quantity, $(unitId).value);
  }

  function fluidLabel() {
    return META.fluids.find((f) => f.fluid === fluidSelect.value)?.name || fluidSelect.value;
  }

  async function refreshSat() {
    const by = $('#rs-by').value;
    const value = numValue('#rs-value', '#rs-value-unit', by === 'temperature' ? 'temperature' : 'pressure');
    if (value === null) return;
    try {
      const res = await api.post('/refrigerant/saturation', {
        fluid: fluidSelect.value, by, value, reference: refSelect.value,
      });
      clearError($('#rs-errors'));
      const items = [
        { label: '饱和温度（泡点）', v: res.t_bubble_k, quantity: 'temperature', emphasis: true },
        { label: '饱和温度（露点）', v: res.t_dew_k, quantity: 'temperature', emphasis: true },
        { label: '饱和压力（泡点）', v: res.p_bubble_pa, quantity: 'pressure', emphasis: true },
        { label: '饱和压力（露点）', v: res.p_dew_pa, quantity: 'pressure' },
        { label: '温度滑移', v: res.temperature_glide_k, quantity: 'temperature_difference' },
        { label: '饱和液密度 ρf', v: res.rho_f_kgm3, quantity: 'density' },
        { label: '饱和汽密度 ρg', v: res.rho_g_kgm3, quantity: 'density' },
        { label: '饱和液比容 vf', v: res.v_f_m3kg, unit: 'm³/kg' },
        { label: '饱和汽比容 vg', v: res.v_g_m3kg, unit: 'm³/kg' },
        { label: '饱和液比焓 hf', v: res.h_f_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '饱和汽比焓 hg', v: res.h_g_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '汽化潜热 r', v: res.latent_heat_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '饱和液比熵 sf', v: res.s_f_jkgk, quantity: 'entropy_specific' },
        { label: '饱和汽比熵 sg', v: res.s_g_jkgk, quantity: 'entropy_specific' },
      ];
      renderResult($('#rs-results'), {
        mediumLabel: fluidLabel(),
        reference: res.reference,
        source: res.source,
        warnings: res.warnings || [],
        items,
      });
      setExport($('#rs-export'), { title: `${fluidSelect.value} 饱和性质`, rows: baseRows(items) });
    } catch (err) {
      showError($('#rs-errors'), err);
    }
  }

  async function refreshSuper() {
    const p = numValue('#rsup-p', '#rsup-p-unit', 'pressure');
    const t = numValue('#rsup-t', '#rsup-t-unit', 'temperature');
    if (p === null || t === null) return;
    try {
      const res = await api.post('/refrigerant/superheated', {
        fluid: fluidSelect.value, p_pa: p, t_k: t, reference: refSelect.value,
      });
      clearError($('#rsup-errors'));
      const items = [
        { label: '压力 P', v: res.p_pa, quantity: 'pressure' },
        { label: '温度 T', v: res.t_k, quantity: 'temperature', emphasis: true },
        { label: '饱和温度', v: res.t_sat_k, quantity: 'temperature' },
        { label: '过热度', v: res.superheat_k, quantity: 'temperature_difference' },
        { label: '比容 v', v: res.v_m3kg, unit: 'm³/kg' },
        { label: '密度 ρ', v: res.rho_kgm3, quantity: 'density' },
        { label: '比焓 h', v: res.h_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '比熵 s', v: res.s_jkgk, quantity: 'entropy_specific' },
        { label: '定压比热 cp', v: res.cp_jkgk, quantity: 'entropy_specific' },
        { label: '定容比热 cv', v: res.cv_jkgk, quantity: 'entropy_specific' },
      ];
      renderResult($('#rsup-results'), {
        mediumLabel: fluidLabel(), phase: res.phase, reference: res.reference, source: res.source,
        warnings: res.warnings || [], items,
      });
      setExport($('#rsup-export'), { title: `${fluidSelect.value} 过热状态`, rows: baseRows(items) });
    } catch (err) {
      showError($('#rsup-errors'), err);
    }
  }

  async function refreshTwo() {
    const p = numValue('#rtwo-p', '#rtwo-p-unit', 'pressure');
    if (p === null) return;
    const x = twoBasis.basis === 'x' ? Number($('#rtwo-x').value) : null;
    const h = twoBasis.basis === 'h' ? numValue('#rtwo-h', '#rtwo-h-unit', 'energy_specific') : null;
    if ((twoBasis.basis === 'x' && !Number.isFinite(x)) || (twoBasis.basis === 'h' && h === null)) return;
    try {
      const res = await api.post('/refrigerant/two_phase', {
        fluid: fluidSelect.value, p_pa: p, x: x ?? undefined, h_jkg: h ?? undefined,
        reference: refSelect.value,
      });
      clearError($('#rtwo-errors'));
      const items = [
        { label: '干度 x', v: res.x, quantity: 'fraction', emphasis: true },
        { label: '压力 P', v: res.p_pa, quantity: 'pressure' },
        { label: '温度（泡点）', v: res.t_bubble_k, quantity: 'temperature', emphasis: true },
        { label: '温度（露点）', v: res.t_dew_k, quantity: 'temperature' },
        { label: '温度（按干度）', v: res.t_k, quantity: 'temperature' },
        { label: '比容 v', v: res.v_m3kg, unit: 'm³/kg' },
        { label: '密度 ρ', v: res.rho_kgm3, quantity: 'density' },
        { label: '比焓 h', v: res.h_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '比熵 s', v: res.s_jkgk, quantity: 'entropy_specific' },
      ];
      renderResult($('#rtwo-results'), {
        mediumLabel: fluidLabel(), phase: '两相', reference: res.reference, source: res.source,
        warnings: res.warnings || [], items,
      });
      setExport($('#rtwo-export'), { title: `${fluidSelect.value} 两相状态`, rows: baseRows(items) });
    } catch (err) {
      showError($('#rtwo-errors'), err);
    }
  }

  async function refreshTable() {
    const by = $('#rtab-by').value;
    const q = by === 'temperature' ? 'temperature' : 'pressure';
    const start = numValue('#rtab-start', '#rtab-start-unit', q);
    const end = numValue('#rtab-end', '#rtab-end-unit', q);
    const step = numValue('#rtab-step', '#rtab-step-unit', by === 'temperature' ? 'temperature_difference' : 'pressure');
    if (start === null || end === null || step === null) return;
    try {
      const res = await api.post('/refrigerant/pt_table', {
        fluid: fluidSelect.value, by, start, end, step, reference: refSelect.value,
      });
      clearError($('#rtab-errors'));
      const rows = res.rows.map((r) => [
        U.show(r.t_bubble_k, 'temperature').text,
        U.show(r.t_dew_k, 'temperature').text,
        U.show(r.p_bubble_pa, 'pressure').text,
        U.show(r.p_dew_pa, 'pressure').text,
      ]);
      renderResult($('#rtab-results'), {
        mediumLabel: fluidLabel(), reference: res.reference, source: res.source,
        table: {
          headers: [
            `泡点温度（${U.symbol('temperature')}）`,
            `露点温度（${U.symbol('temperature')}）`,
            `泡点压力（${U.symbol('pressure')}）`,
            `露点压力（${U.symbol('pressure')}）`,
          ],
          rows,
          note: '整表由状态方程实时生成；混合物按泡点/露点分别给出。',
        },
      });
      // 用后端子集生成 CSV，保证换算与显示一致
      const exportRows = res.rows.map((r) => [
        U.show(r.t_bubble_k, 'temperature').text,
        U.show(r.t_dew_k, 'temperature').text,
        U.show(r.p_bubble_pa, 'pressure').text,
      ]);
      setExport($('#rtab-export'), {
        title: `${fluidSelect.value} P-T 对照表`,
        rows: exportRows.map((r, i) => [`第 ${i + 1} 行`, `T泡 ${r[0]} / T露 ${r[1]}`, `P ${r[2]} ${U.symbol('pressure')}`]),
      });
    } catch (err) {
      showError($('#rtab-errors'), err);
    }
  }

  function refresh() {
    if (mode.mode === 'sat') refreshSat();
    else if (mode.mode === 'super') refreshSuper();
    else if (mode.mode === 'two') refreshTwo();
    else refreshTable();
  }

  section.addEventListener('input', debounce(refresh, 250));
  section.addEventListener('change', (e) => { if (e.target.matches('select')) refresh(); });
  section.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input')) refresh(); });

  registerPanel('refrig', { refresh });
}

/* ---------------- 湿空气 ---------------- */

function initMoistAirPanel() {
  const section = $('#panel-moistair');
  const pairBox = $('#ma-pairs');
  const fieldsBox = $('#ma-fields');
  const errors = $('#ma-errors');
  const results = $('#ma-results');
  const exportBar = $('#ma-export');
  const revErrors = $('#mr-errors');
  const revResults = $('#mr-results');
  const revExport = $('#mr-export');

  fillUnits($('#ma-p-unit'), 'pressure');
  $('#ma-p').value = String(U.fromSI(META.defaults.p_atm_pa, 'pressure', $('#ma-p-unit').value));
  fillUnits($('#mr-h-unit'), 'energy_specific');

  const pairs = META.media.find((m) => m.medium === 'moist_air').pairs;
  const st = { pair: pairs[0], mode: 'state' };

  for (const pair of pairs) {
    const c = el('button', 'chip', pair.map((k) => PARAM[k]?.label.split(' ')[0] || k).join(' + '));
    c.type = 'button';
    c.dataset.pair = pair.join(',');
    c.addEventListener('click', () => {
      st.pair = pair;
      $$('.chip', pairBox).forEach((x) => x.classList.toggle('active', x === c));
      buildFields();
    });
    pairBox.append(c);
  }

  function buildFields() {
    fieldsBox.innerHTML = '';
    for (const key of st.pair) fieldsBox.append(buildParamField(key));
    const defaults = { t: 20, rh: 50, tw: 15, tdp: 10, w: 8, h: 50, pv: 1.5 };
    for (const wrap of $$('.field', fieldsBox)) {
      const input = $('input', wrap);
      const key = input.dataset.key;
      if (defaults[key] !== undefined) input.value = String(defaults[key]);
      const select = $('select', wrap);
      if (select && (key === 'rh' || key === 'x')) select.style.display = 'none';
    }
    refresh();
  }

  function pAtm() {
    return U.toSI(Number($('#ma-p').value), 'pressure', $('#ma-p-unit').value);
  }

  function gather() {
    const values = {};
    for (const wrap of $$('.field', fieldsBox)) {
      const input = $('input', wrap);
      const val = readParam(wrap);
      if (val === null) return null;
      values[input.dataset.key] = val;
    }
    return values;
  }

  async function refreshState() {
    const values = gather();
    if (!values) return;
    try {
      const res = await api.post('/moistair/state', { pair: st.pair, values, p_pa: pAtm() });
      clearError(errors);
      const items = [
        { label: '干球温度 t', v: res.t_k, quantity: 'temperature', emphasis: true },
        { label: '湿球温度 tw', v: res.tw_k, quantity: 'temperature', emphasis: true },
        { label: '露点温度 tdp', v: res.tdp_k, quantity: 'temperature', emphasis: true },
        { label: '相对湿度 φ', v: res.rh_pct, quantity: 'percent', emphasis: true },
        { label: '含湿量 d', v: res.w_kgkg, quantity: 'humidity_ratio', emphasis: true },
        { label: '比焓 h', v: res.h_jkg, quantity: 'energy_specific', emphasis: true },
        { label: '水蒸气分压力 pv', v: res.pv_pa, quantity: 'pressure' },
        { label: '饱和含湿量', v: res.ws_kgkg, quantity: 'humidity_ratio' },
        { label: '饱和度', v: res.degree_of_saturation_pct, quantity: 'percent' },
        { label: '比容 v', v: res.v_m3kg, unit: 'm³/kg' },
        { label: '密度 ρ', v: res.rho_kgm3, quantity: 'density' },
      ];
      renderResult(results, {
        mediumLabel: '湿空气', phase: res.phase, source: res.source,
        warnings: res.warnings || [], items,
      });
      setExport(exportBar, { title: '湿空气状态点', rows: baseRows(items) });
    } catch (err) {
      showError(errors, err);
    }
  }

  function setupReverseUnits() {
    const other = $('#mr-other').value;
    const q = other === 'w' ? 'humidity_ratio' : other === 'rh' ? 'percent' : other === 'tdp' ? 'temperature' : 'pressure';
    fillUnits($('#mr-value-unit'), q, other === 'tdp' ? 'C' : undefined);
  }

  async function refreshReverse() {
    const h = U.toSI(Number($('#mr-h').value), 'energy_specific', $('#mr-h-unit').value);
    const other = $('#mr-other').value;
    const q = other === 'w' ? 'humidity_ratio' : other === 'rh' ? 'percent' : other === 'tdp' ? 'temperature' : 'pressure';
    if ($('#mr-value').value.trim() === '') return;
    const value = U.toSI(Number($('#mr-value').value), q, $('#mr-value-unit').value);
    if (!Number.isFinite(h) || !Number.isFinite(value)) return;
    try {
      const res = await api.post('/moistair/reverse', { h_jkg: h, other, value, p_pa: pAtm() });
      clearError(revErrors);
      const items = [];
      const rows = res.solutions.map((s, i) => {
        if (i === 0) {
          items.push(
            { label: '干球温度 t', v: s.t_k, quantity: 'temperature', emphasis: true },
            { label: '相对湿度 φ', v: s.rh_pct, quantity: 'percent' },
            { label: '含湿量 d', v: s.w_kgkg, quantity: 'humidity_ratio' },
            { label: '湿球温度 tw', v: s.tw_k, quantity: 'temperature' },
            { label: '露点温度 tdp', v: s.tdp_k, quantity: 'temperature' },
            { label: '状态', text: s.phase },
          );
        }
        return [`解 ${i + 1}`, U.show(s.t_k, 'temperature').text, U.show(s.rh_pct, 'percent').text, U.show(s.w_kgkg, 'humidity_ratio').text];
      });
      renderResult(revResults, {
        mediumLabel: '湿空气反查',
        source: 'ASHRAE 湿空气模型',
        warnings: res.count > 1 ? ['存在多个温度解，请按相区选择'] : [],
        items,
        table: {
          headers: ['解', `温度（${U.symbol('temperature')}）`, `相对湿度（${U.symbol('percent')}）`, `含湿量（${U.symbol('humidity_ratio')}）`],
          rows,
          note: res.count === 0 ? '在合理温度范围内无解。' : '',
        },
      });
      setExport(revExport, { title: '湿空气反查', rows: baseRows(items) });
    } catch (err) {
      showError(revErrors, err);
    }
  }

  function refresh() {
    if ($('#ma-mode .seg.active')?.dataset.mode === 'reverse') refreshReverse();
    else refreshState();
  }

  $$('#ma-mode .seg').forEach((b) => b.addEventListener('click', () => {
    st.mode = b.dataset.mode;
    $$('#ma-mode .seg').forEach((x) => x.classList.toggle('active', x === b));
    $('#ma-state-pane').hidden = st.mode !== 'state';
    $('#ma-reverse-pane').hidden = st.mode !== 'reverse';
    refresh();
  }));

  $('#mr-other').addEventListener('change', () => { setupReverseUnits(); refresh(); });

  section.addEventListener('input', debounce(refresh, 250));
  section.addEventListener('change', (e) => { if (e.target.matches('select')) refresh(); });
  section.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input')) refresh(); });

  setupReverseUnits();
  buildFields();
  registerPanel('moistair', { refresh });
}

/* ---------------- 制冷循环 ---------------- */

/* 各循环在 p-h 图上的回路（点标签顺序）与等焓节流段（虚线，按段终点标签标记） */
const LOOP_DEFS = {
  basic: { loop: ['1', '2', '3', '4'], dashed: ['4'] },
  superheat_subcool: { loop: ['1', "1'", '2', '3', "3'", '4'], dashed: ['4'] },
  regenerator: { loop: ['1', "1'", '2', '3', "3'", '4'], dashed: ['4'] },
  two_stage_complete: { loop: ['1', "1'", '2', "2'", '3', "3'", '4', '5'], dashed: ["3'", '5'] },
  two_stage_incomplete: { loop: ['1', "1'", '2', "2'", '3', "3'", '4'], dashed: ['4'] },
};
const CASCADE_LOOPS = {
  "低温级": { loop: ['1', "1'", '2', '3'], dashed: ['3'] },
  "高温级": { loop: ['4', "4'", '5', '6'], dashed: ['6'] },
};

function drawLgph(container, sat, pts, loop, dashedEnds) {
  if (!sat || !sat.length || !pts.length) return;
  const W = 760, H = 430;
  const m = { l: 62, r: 24, t: 24, b: 42 };
  const canvas = document.createElement('canvas');
  canvas.className = 'lgph';
  canvas.width = W;
  canvas.height = H;
  container.append(canvas);
  const ctx = canvas.getContext('2d');
  const css = getComputedStyle(document.documentElement);
  const c = (name, fb) => css.getPropertyValue(name).trim() || fb;
  const ink = c('--ink', '#242b32');
  const muted = c('--muted', '#89949d');
  const line = c('--line-strong', '#bdc7cd');
  const brand = c('--brand', '#288f87');
  const accent = c('--accent', '#a66a1c');

  const hs = [];
  for (const s of sat) hs.push(s.h_f_jkg / 1000, s.h_g_jkg / 1000);
  for (const p of pts) hs.push(p.h_jkg / 1000);
  const ps = sat.map((s) => s.p_pa / 1e6);
  for (const p of pts) ps.push(p.p_pa / 1e6);
  let hMin = Math.min(...hs), hMax = Math.max(...hs);
  let pMax = Math.max(...ps), pMin = Math.min(...ps);
  hMin -= (hMax - hMin) * 0.06;
  hMax += (hMax - hMin) * 0.06 + (hMax - hMin) * 0.06;
  const lMin = Math.log10(pMin) - 0.06;
  const lMax = Math.log10(pMax) + 0.06;
  const X = (h) => m.l + (h - hMin) / (hMax - hMin) * (W - m.l - m.r);
  const Y = (p) => m.t + (lMax - Math.log10(p)) / (lMax - lMin) * (H - m.t - m.b);

  ctx.fillStyle = c('--panel', '#ffffff');
  ctx.fillRect(0, 0, W, H);
  ctx.font = '11px ' + c('--mono', 'Consolas');
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (let e = Math.ceil(lMin); e <= Math.floor(lMax); e++) {
    const y = Y(10 ** e);
    ctx.strokeStyle = line;
    ctx.beginPath();
    ctx.moveTo(m.l, y);
    ctx.lineTo(W - m.r, y);
    ctx.stroke();
    ctx.fillStyle = muted;
    ctx.fillText(`${10 ** e} MPa`, m.l - 6, y);
  }
  ctx.textAlign = 'center';
  ctx.textBaseline = 'top';
  for (let i = 0; i <= 5; i++) {
    const h = hMin + (hMax - hMin) * i / 5;
    const x = X(h);
    ctx.strokeStyle = line;
    ctx.globalAlpha = 0.5;
    ctx.beginPath();
    ctx.moveTo(x, m.t);
    ctx.lineTo(x, H - m.b);
    ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.fillStyle = muted;
    ctx.fillText(fmtNumber(h), x, H - m.b + 6);
  }
  ctx.fillStyle = ink;
  ctx.fillText('比焓 h（kJ/kg）', (m.l + W - m.r) / 2, H - m.b + 20);

  const path = (points, style, width) => {
    ctx.strokeStyle = style;
    ctx.lineWidth = width;
    ctx.beginPath();
    points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.stroke();
  };
  ctx.lineWidth = 1.4;
  ctx.globalAlpha = 0.75;
  path(sat.map((s) => [X(s.h_f_jkg / 1000), Y(s.p_pa / 1e6)]), brand, 1.4);
  path(sat.map((s) => [X(s.h_g_jkg / 1000), Y(s.p_pa / 1e6)]), brand, 1.4);
  ctx.globalAlpha = 1;

  const map = Object.fromEntries(pts.map((p) => [p.label, p]));
  const seg = (a, b, dashed) => {
    if (!a || !b) return;
    ctx.setLineDash(dashed ? [5, 4] : []);
    path([[X(a.h_jkg / 1000), Y(a.p_pa / 1e6)], [X(b.h_jkg / 1000), Y(b.p_pa / 1e6)]], ink, 1.7);
    ctx.setLineDash([]);
  };
  for (let i = 0; i < loop.length - 1; i++) {
    seg(map[loop[i]], map[loop[i + 1]], dashedEnds.includes(loop[i + 1]));
  }
  seg(map[loop[loop.length - 1]], map[loop[0]], dashedEnds.includes(loop[0]));

  ctx.textAlign = 'left';
  ctx.textBaseline = 'bottom';
  for (const p of pts) {
    const x = X(p.h_jkg / 1000), y = Y(p.p_pa / 1e6);
    ctx.fillStyle = accent;
    ctx.fillRect(x - 3.5, y - 3.5, 7, 7);
    ctx.fillStyle = ink;
    ctx.fillText(p.label, x + 6, y - 4);
  }
}

function initCyclePanel() {
  const section = $('#panel-cycle');
  const fluidSelect = $('#cy-fluid');
  const refSelect = $('#cy-reference');
  for (const f of META.fluids) {
    const o = el('option', null, f.name);
    o.value = f.fluid;
    fluidSelect.append(o);
  }
  fluidSelect.value = 'R134a';
  for (const r of META.reference_states) {
    const o = el('option', null, r.name);
    o.value = r.name;
    o.title = r.description;
    refSelect.append(o);
  }
  refSelect.value = 'IIR';

  fillUnits($('#cy-te-unit'), 'temperature');
  fillUnits($('#cy-tc-unit'), 'temperature');
  fillUnits($('#cy-sh-unit'), 'temperature_difference');
  fillUnits($('#cy-sc-unit'), 'temperature_difference');
  fillUnits($('#cy-q-unit'), 'power');
  fillUnits($('#cy-tm-unit'), 'temperature');
  fillUnits($('#cy-coil-unit'), 'temperature_difference');
  fillUnits($('#cy-approach-unit'), 'temperature_difference');
  for (const id of ['suction', 'liquid', 'discharge']) {
    fillUnits($(`#cy-ov-${id}-t-unit`), 'temperature');
  }
  const htSelect = $('#cy-fluid-ht');
  for (const f of META.fluids) {
    const o = el('option', null, f.name);
    o.value = f.fluid;
    htSelect.append(o);
  }
  htSelect.value = fluidSelect.value;
  $('#cy-te').value = String(U.fromSI(278.15, 'temperature', $('#cy-te-unit').value));
  $('#cy-tc').value = String(U.fromSI(313.15, 'temperature', $('#cy-tc-unit').value));
  $('#cy-sh').value = '5';
  $('#cy-sc').value = '3';
  $('#cy-eta').value = '0.80';
  $('#cy-eta-hp').value = '';
  $('#cy-coil').value = '5';
  $('#cy-approach').value = '5';

  const BATCH2 = ['two_stage_complete', 'two_stage_incomplete', 'cascade'];
  const st = { cycle: 'basic' };
  function syncCycleVisibility() {
    const batch2 = BATCH2.includes(st.cycle);
    $('#cy-sh-wrap').hidden = st.cycle !== 'superheat_subcool';
    $('#cy-sc-wrap').hidden = st.cycle !== 'superheat_subcool';
    $('#cy-eta-wrap').hidden = $('#cy-ov-discharge').value === 't';
    $('#cy-tm-wrap').hidden = !batch2;
    $('#cy-coil-wrap').hidden = st.cycle !== 'two_stage_incomplete';
    $('#cy-approach-wrap').hidden = st.cycle !== 'cascade';
    $('#cy-eta-hp-wrap').hidden = !batch2;
    $('#cy-fluid-ht-wrap').hidden = st.cycle !== 'cascade';
    $('#cy-ov-row').hidden = batch2;
  }
  $$('#cy-type .seg').forEach((b) => b.addEventListener('click', () => {
    st.cycle = b.dataset.cycle;
    $$('#cy-type .seg').forEach((x) => x.classList.toggle('active', x === b));
    syncCycleVisibility();
    refresh();
  }));

  for (const id of ['suction', 'liquid', 'discharge']) {
    $(`#cy-ov-${id}`).addEventListener('change', () => {
      $(`#cy-ov-${id}-wrap`).hidden = $(`#cy-ov-${id}`).value !== 't';
      if (id === 'discharge') syncCycleVisibility();
      refresh();
    });
  }

  function numValue(id, unitId, quantity) {
    const input = $(id);
    if (!input || input.value.trim() === '') return null;
    const val = Number(input.value);
    if (!Number.isFinite(val)) return null;
    return U.toSI(val, quantity, $(unitId).value);
  }

  function overridesPayload() {
    const overrides = {};
    const map = { suction: 't_suction_k', liquid: 't_liquid_k', discharge: 't_discharge_k' };
    for (const [key, name] of Object.entries(map)) {
      if ($(`#cy-ov-${key}`).value !== 't') continue;
      const v = numValue(`#cy-ov-${key}-t`, `#cy-ov-${key}-t-unit`, 'temperature');
      if (v === null) return null;
      overrides[name] = v;
    }
    return overrides;
  }

  async function refresh() {
    const te = numValue('#cy-te', '#cy-te-unit', 'temperature');
    const tc = numValue('#cy-tc', '#cy-tc-unit', 'temperature');
    if (te === null || tc === null) return;
    const batch2 = BATCH2.includes(st.cycle);
    const overrides = batch2 ? {} : overridesPayload();
    if (overrides === null) return;
    const eta = batch2 || $('#cy-ov-discharge').value !== 't' ? Number($('#cy-eta').value) : null;
    const etaHpRaw = $('#cy-eta-hp').value.trim();
    const sh = numValue('#cy-sh', '#cy-sh-unit', 'temperature_difference');
    const sc = numValue('#cy-sc', '#cy-sc-unit', 'temperature_difference');
    const q = numValue('#cy-q', '#cy-q-unit', 'power');
    const tmRaw = $('#cy-tm').value.trim();
    try {
      const res = await api.post('/cycle/solve', {
        fluid: fluidSelect.value,
        cycle: st.cycle,
        t_evap_k: te,
        t_cond_k: tc,
        superheat_k: st.cycle === 'basic' ? 0 : (sh ?? undefined),
        subcool_k: st.cycle === 'superheat_subcool' ? (sc ?? undefined) : 0,
        eta_isen: eta === null || !Number.isFinite(eta) ? undefined : eta,
        q_evap_kw: q === null ? undefined : q / 1000,
        overrides: Object.keys(overrides).length ? overrides : undefined,
        reference: refSelect.value,
        t_middle_k: tmRaw === '' ? undefined : U.toSI(Number(tmRaw), 'temperature', $('#cy-tm-unit').value),
        eta_isen_hp: etaHpRaw === '' ? undefined : Number(etaHpRaw),
        subcool_coil_k: st.cycle === 'two_stage_incomplete'
          ? numValue('#cy-coil', '#cy-coil-unit', 'temperature_difference') ?? undefined : undefined,
        approach_k: st.cycle === 'cascade'
          ? numValue('#cy-approach', '#cy-approach-unit', 'temperature_difference') ?? undefined : undefined,
        fluid_ht: st.cycle === 'cascade' ? htSelect.value : undefined,
      });
      clearError($('#cy-errors'));
      renderCycle(res);
    } catch (err) {
      showError($('#cy-errors'), err);
    }
  }

  function renderCycle(res) {
    const perf = res.performance;
    const batch2 = BATCH2.includes(res.cycle);
    const items = [
      { label: '蒸发压力 Pe', v: perf.p_evap_pa, quantity: 'pressure', emphasis: true },
      { label: batch2 ? '中间压力 Pm' : '冷凝压力 Pc', v: batch2 ? perf.p_middle_pa : perf.p_cond_pa, quantity: 'pressure', emphasis: true },
      { label: '冷凝压力 Pc', v: perf.p_cond_pa, quantity: 'pressure', emphasis: true },
      batch2
        ? { label: '压比（低压级 / 高压级）', text: `${fmtNumber(perf.pressure_ratio_low)} / ${fmtNumber(perf.pressure_ratio_high)}` }
        : { label: '压比 π', v: perf.pressure_ratio, unit: '-' },
      { label: 'q₀ 蒸发段有效制冷量', v: perf.q0_evap_jkg, quantity: 'energy_specific', emphasis: true },
    ];
    if (perf.q_superheat_jkg !== undefined) {
      items.push(
        { label: '吸气过热段吸热量', v: perf.q_superheat_jkg, quantity: 'energy_specific' },
        { label: "q₀′ 含过热合计", v: perf.q0_total_jkg, quantity: 'energy_specific' },
      );
    }
    items.push(
      { label: batch2 ? '低压级单位压缩功' : '单位压缩功 w', v: perf.w_low_jkg, quantity: 'energy_specific', emphasis: true },
      { label: batch2 ? '高压级单位压缩功' : '冷凝放热量 qₖ', v: batch2 ? perf.w_high_jkg : perf.qk_jkg, quantity: 'energy_specific' },
      { label: 'COP（理论）', v: perf.cop_theoretical, unit: '-', emphasis: true },
      { label: 'COP（实际，ηs 已计入）', v: perf.cop_actual, unit: '-', emphasis: true },
      { label: '单位容积制冷量 qv', v: perf.qv_jm3 / 1000, unit: 'kJ/m³' },
      batch2
        ? { label: '排气温度（低压级 / 高压级）', text: `${U.show(perf.t_discharge_low_k, 'temperature').text} / ${U.show(perf.t_discharge_high_k, 'temperature').text}` }
        : { label: '排气温度', v: perf.t_discharge_k, quantity: 'temperature' },
    );
    if (batch2) {
      items.push(
        { label: perf.mass_ratio_note || '流量比', text: fmtNumber(perf.mass_ratio) },
        { label: '总单位压缩功（折算至蒸发器每 kg）', v: perf.w_jkg, quantity: 'energy_specific' },
        { label: '冷凝放热量 qₖ（折算）', v: perf.qk_jkg, quantity: 'energy_specific' },
        { label: '实际等熵效率（低压 / 高压级）', text: `${fmtNumber(perf.eta_isen_actual_lp)} / ${fmtNumber(perf.eta_isen_actual_hp)}` },
      );
      if (perf.cop_low_stage !== undefined) {
        items.push(
          { label: '低温级 COP', v: perf.cop_low_stage, unit: '-' },
          { label: '高温级 COP', v: perf.cop_high_stage, unit: '-' },
        );
      }
      if (perf.t_ht_evap_k !== undefined) {
        items.push(
          { label: '高温级蒸发温度', v: perf.t_ht_evap_k, quantity: 'temperature' },
          { label: '复叠换热温差', v: perf.approach_k, quantity: 'temperature_difference' },
        );
      }
      if (res.cycle === 'two_stage_incomplete') {
        items.push({ label: '节流前温度', v: perf.t_liquid_before_valve_k, quantity: 'temperature' });
      } else {
        items.push({ label: '节流前温度（中间冷却器液）', v: perf.t_liquid_before_valve_k, quantity: 'temperature' });
      }
    } else {
      items.push(
        { label: '吸气过热度（实际）', v: perf.superheat_suction_k, quantity: 'temperature_difference' },
        { label: '节流前过冷度（实际）', v: perf.subcool_liquid_k, quantity: 'temperature_difference' },
        { label: '实际等熵效率', v: perf.eta_isen_actual, quantity: 'fraction' },
      );
    }
    if (perf.mass_flow_low_kgs !== undefined) {
      items.push(
        { label: batch2 ? '质量流量（低压级 / 低温级）' : '制冷剂质量流量', v: perf.mass_flow_low_kgs, quantity: 'mass_flow', emphasis: true },
        { label: batch2 ? '质量流量（高压级 / 高温级）' : '压缩机功率', v: batch2 ? perf.mass_flow_high_kgs : perf.power_compressor_kw * 1000, quantity: batch2 ? 'mass_flow' : 'power', emphasis: true },
        { label: batch2 ? '压缩机功率' : '冷凝器负荷', v: batch2 ? perf.power_compressor_kw * 1000 : perf.q_condenser_kw * 1000, quantity: 'power' },
        { label: batch2 ? '冷凝器负荷' : '吸气容积流量', v: batch2 ? perf.q_condenser_kw * 1000 : perf.volume_flow_m3s, quantity: batch2 ? 'power' : 'flow_volume' },
      );
    }

    const showStage = batch2;
    const rows = res.points.map((p) => [
      p.label,
      ...(showStage ? [p.stage || ''] : []),
      p.name,
      U.show(p.t_k, 'temperature').text,
      U.show(p.p_pa, 'pressure').text,
      U.show(p.h_jkg, 'energy_specific').text,
      U.show(p.s_jkgk, 'entropy_specific').text,
      fmtNumber(p.v_m3kg),
      U.show(p.rho_kgm3, 'density').text,
      p.x !== null && p.x !== undefined ? `x = ${fmtNumber(p.x)}` : p.phase,
    ]);

    renderResult($('#cy-results'), {
      mediumLabel: `${res.fluid_name}${res.fluid_ht_name ? ` + ${res.fluid_ht_name}` : ''} · ${res.cycle_label}`,
      reference: res.reference,
      source: res.source,
      warnings: res.warnings || [],
      items,
      table: {
        headers: ['点', ...(showStage ? ['级'] : []), '位置', `T（${U.symbol('temperature')}）`, `P（${U.symbol('pressure')}）`,
          `h（${U.symbol('energy_specific')}）`, `s（${U.symbol('entropy_specific')}）`,
          'v m³/kg', `ρ（${U.symbol('density')}）`, '相区 / 干度'],
        rows,
        note: '推导口径：吴业正《制冷原理及设备》；h、s 随所选基准整体平移。',
      },
    });

    const holder = $('#cy-results');
    const CAP = 'p-h 简图（纵轴 lgP）：饱和包络线 + 循环框线，虚线为等焓节流，无等温/等熵线网格。';
    if (res.lgph && res.lgph.saturation && res.lgph.saturation.length) {
      const def = LOOP_DEFS[res.cycle] || LOOP_DEFS.basic;
      holder.append(el('p', 'hint', CAP));
      drawLgph(holder, res.lgph.saturation, res.points, def.loop, def.dashed);
    } else if (res.lgph_stages && res.lgph_stages.length) {
      for (const st of res.lgph_stages) {
        const stagePts = res.points.filter((p) => p.stage === st.stage);
        const def = CASCADE_LOOPS[st.stage] || CASCADE_LOOPS['低温级'];
        holder.append(el('p', 'hint', `${st.stage} p-h 简图（工质 ${st.fluid_name}）：${CAP}`));
        drawLgph(holder, st.saturation, stagePts, def.loop, def.dashed);
      }
    } else {
      holder.append(el('p', 'hint', '当前循环暂不提供 p-h 简图，数值见上表。'));
    }

    setExport($('#cy-export'), {
      title: `${res.fluid_name}${res.fluid_ht_name ? ` + ${res.fluid_ht_name}` : ''} ${res.cycle_label}`,
      rows: [
        ...baseRows(items),
        ...res.points.map((p) => [`点 ${p.label} ${p.name}`,
          `T=${U.show(p.t_k, 'temperature').text}，P=${U.show(p.p_pa, 'pressure').text}，h=${U.show(p.h_jkg, 'energy_specific').text}，s=${U.show(p.s_jkgk, 'entropy_specific').text}`]),
      ],
    });
  }

  section.addEventListener('input', debounce(refresh, 250));
  section.addEventListener('change', (e) => { if (e.target.matches('select')) refresh(); });
  section.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input')) refresh(); });

  syncCycleVisibility();
  registerPanel('cycle', { refresh });
}

/* ---------------- 蒸汽表 ---------------- */

function initSteamPanel() {
  const section = $('#panel-steam');

  fillUnits($('#st-value-unit'), 'pressure');
  fillUnits($('#stab-start-unit'), 'pressure');
  fillUnits($('#stab-end-unit'), 'pressure');
  fillUnits($('#stab-step-unit'), 'pressure');
  $('#st-value').value = String(U.fromSI(100000, 'pressure', $('#st-value-unit').value));
  $('#stab-start').value = String(U.fromSI(0.1e6, 'pressure', $('#stab-start-unit').value));
  $('#stab-end').value = String(U.fromSI(1.6e6, 'pressure', $('#stab-end-unit').value));
  $('#stab-step').value = String(U.fromSI(0.1e6, 'pressure', $('#stab-step-unit').value));

  const mode = { mode: 'point' };
  $$('#steam-mode .seg').forEach((b) => b.addEventListener('click', () => {
    mode.mode = b.dataset.mode;
    $$('#steam-mode .seg').forEach((x) => x.classList.toggle('active', x === b));
    $('#steam-point-pane').hidden = mode.mode !== 'point';
    $('#steam-table-pane').hidden = mode.mode !== 'table';
    refresh();
  }));

  $('#st-by').addEventListener('change', () => {
    fillUnits($('#st-value-unit'), $('#st-by').value === 'temperature' ? 'temperature' : 'pressure');
    $('#st-value').value = '';
    refresh();
  });

  $('#stab-by').addEventListener('change', () => {
    const q = $('#stab-by').value === 'temperature' ? 'temperature' : 'pressure';
    fillUnits($('#stab-start-unit'), q);
    fillUnits($('#stab-end-unit'), q);
    fillUnits($('#stab-step-unit'), q === 'temperature' ? 'temperature_difference' : 'pressure');
    refresh();
  });

  function numValue(id, unitId, quantity) {
    const input = $(id);
    if (!input || input.value.trim() === '') return null;
    const val = Number(input.value);
    if (!Number.isFinite(val)) return null;
    return U.toSI(val, quantity, $(unitId).value);
  }

  function satItems(res) {
    return [
      { label: '饱和压力 P', v: res.p_sat_pa, quantity: 'pressure', emphasis: true },
      { label: '饱和温度 ts', v: res.t_sat_k, quantity: 'temperature', emphasis: true },
      { label: '饱和液比容 v′', v: res.v_f_m3kg, unit: 'm³/kg' },
      { label: '饱和汽比容 v″', v: res.v_g_m3kg, unit: 'm³/kg' },
      { label: '饱和液密度 ρ′', v: res.rho_f_kgm3, quantity: 'density' },
      { label: '饱和汽密度 ρ″', v: res.rho_g_kgm3, quantity: 'density' },
      { label: '饱和液比焓 h′', v: res.h_f_jkg, quantity: 'energy_specific', emphasis: true },
      { label: '饱和汽比焓 h″', v: res.h_g_jkg, quantity: 'energy_specific', emphasis: true },
      { label: '汽化潜热 r', v: res.r_jkg, quantity: 'energy_specific', emphasis: true },
      { label: '饱和液比熵 s′', v: res.s_f_jkgk, quantity: 'entropy_specific' },
      { label: '饱和汽比熵 s″', v: res.s_g_jkgk, quantity: 'entropy_specific' },
    ];
  }

  async function refreshPoint() {
    const by = $('#st-by').value;
    const value = numValue('#st-value', '#st-value-unit', by === 'temperature' ? 'temperature' : 'pressure');
    if (value === null) return;
    try {
      const res = await api.post('/steam/saturation', { by, value });
      clearError($('#st-errors'));
      const items = satItems(res);
      renderResult($('#st-results'), {
        mediumLabel: '水蒸气',
        phase: '饱和',
        reference: res.reference,
        source: res.source,
        warnings: res.warnings || [],
        items,
        note: '水蒸气表（非制冷剂）；h、s 以三相点（0.01 ℃）饱和液为基准。',
      });
      setExport($('#st-export'), { title: '饱和水蒸气性质', rows: baseRows(items) });
    } catch (err) {
      showError($('#st-errors'), err);
    }
  }

  async function refreshTable() {
    const by = $('#stab-by').value;
    const q = by === 'temperature' ? 'temperature' : 'pressure';
    const stepQ = by === 'temperature' ? 'temperature_difference' : 'pressure';
    const start = numValue('#stab-start', '#stab-start-unit', q);
    const end = numValue('#stab-end', '#stab-end-unit', q);
    const step = numValue('#stab-step', '#stab-step-unit', stepQ);
    if (start === null || end === null || step === null) return;
    try {
      const res = await api.post('/steam/saturation_table', { by, start, end, step });
      clearError($('#stab-errors'));
      const rows = res.rows.map((r) => [
        U.show(r.t_sat_k, 'temperature').text,
        U.show(r.p_sat_pa, 'pressure').text,
        fmtNumber(r.v_f_m3kg),
        fmtNumber(r.v_g_m3kg),
        U.show(r.h_f_jkg, 'energy_specific').text,
        U.show(r.h_g_jkg, 'energy_specific').text,
        U.show(r.r_jkg, 'energy_specific').text,
        U.show(r.s_f_jkgk, 'entropy_specific').text,
        U.show(r.s_g_jkgk, 'entropy_specific').text,
      ]);
      renderResult($('#stab-results'), {
        mediumLabel: '水蒸气',
        reference: res.reference,
        source: res.source,
        table: {
          headers: [
            `ts（${U.symbol('temperature')}）`,
            `P（${U.symbol('pressure')}）`,
            'v′ m³/kg',
            'v″ m³/kg',
            `h′（${U.symbol('energy_specific')}）`,
            `h″（${U.symbol('energy_specific')}）`,
            `r（${U.symbol('energy_specific')}）`,
            `s′（${U.symbol('entropy_specific')}）`,
            `s″（${U.symbol('entropy_specific')}）`,
          ],
          rows,
          note: '整表由 IAPWS-IF97 实时生成；水蒸气表（非制冷剂）。',
        },
      });
      const exportRows = res.rows.map((r, i) => [
        `第 ${i + 1} 行 ts=${U.show(r.t_sat_k, 'temperature').text}`,
        `P=${U.show(r.p_sat_pa, 'pressure').text}，v′=${fmtNumber(r.v_f_m3kg)}，v″=${fmtNumber(r.v_g_m3kg)}，h′=${U.show(r.h_f_jkg, 'energy_specific').text}，h″=${U.show(r.h_g_jkg, 'energy_specific').text}，r=${U.show(r.r_jkg, 'energy_specific').text}，s′=${U.show(r.s_f_jkgk, 'entropy_specific').text}，s″=${U.show(r.s_g_jkgk, 'entropy_specific').text}`,
      ]);
      setExport($('#stab-export'), { title: '饱和水蒸气整表', rows: exportRows });
    } catch (err) {
      showError($('#stab-errors'), err);
    }
  }

  function refresh() {
    if (mode.mode === 'point') refreshPoint();
    else refreshTable();
  }

  section.addEventListener('input', debounce(refresh, 250));
  section.addEventListener('change', (e) => { if (e.target.matches('select')) refresh(); });
  section.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input')) refresh(); });

  refresh();
  registerPanel('steam', { refresh });
}

/* ---------------- 单位换算 ---------------- */

function initConvertPanel() {
  const qSelect = $('#cv-quantity');
  const from = $('#cv-from');
  const to = $('#cv-to');
  const value = $('#cv-value');
  const errors = $('#cv-errors');
  const results = $('#cv-results');
  const exportBar = $('#cv-export');

  for (const q of U.quantities()) {
    const o = el('option', null, U.label(q));
    o.value = q;
    qSelect.append(o);
  }

  function rebuild() {
    const q = qSelect.value;
    fillUnits(from, q);
    fillUnits(to, q);
    const units = U.list(q).map((u) => u.unit);
    const def = U.display(q);
    from.value = def;
    to.value = units.find((u) => u !== def) || def;
    refresh();
  }

  async function refresh() {
    const q = qSelect.value;
    if (value.value.trim() === '' || !q) return;
    try {
      const res = await api.post('/units/convert', {
        value: Number(value.value), quantity: q, from_unit: from.value, to_unit: to.value,
      });
      clearError(errors);
      const fromU = U.unit(q, from.value);
      const toU = U.unit(q, to.value);
      const items = [
        { label: `${value.value} ${fromU?.symbol || from.value} =`, text: `${fmtNumber(res.value)} ${toU?.symbol || to.value}`, emphasis: true },
      ];
      renderResult(results, { mediumLabel: U.label(q), source: '单位换算表由后端 /api/v1/meta 下发', items });
      setExport(exportBar, { title: `${U.label(q)}单位换算`, rows: [[`${value.value} ${fromU?.symbol || from.value}`, fmtNumber(res.value), toU?.symbol || to.value]] });
    } catch (err) {
      showError(errors, err);
    }
  }

  qSelect.addEventListener('change', rebuild);
  from.addEventListener('change', refresh);
  to.addEventListener('change', refresh);
  value.addEventListener('input', debounce(refresh, 250));

  rebuild();
  registerPanel('convert', { refresh });
}

/* ---------------- 单位抽屉 ---------------- */

function buildUnitDrawer() {
  const body = $('#unit-drawer-body');
  body.innerHTML = '';
  for (const q of U.quantities()) {
    const row = el('div', 'drawer-row');
    row.append(el('span', null, U.label(q)));
    const select = el('select');
    for (const u of U.list(q)) {
      const o = el('option', null, u.symbol || u.unit);
      o.value = u.unit;
      select.append(o);
    }
    select.value = U.display(q);
    select.addEventListener('change', () => {
      U.set(q, select.value);
      const panel = panels[currentPanel];
      if (panel?.refresh) panel.refresh();
    });
    row.append(select);
    body.append(row);
  }
}

/* ---------------- 页面生命周期（关页停服） ---------------- */

function initLifecycle() {
  const btn = $('#btn-lifecycle');
  const label = $('#btn-lifecycle-label');
  if (!btn) return;
  const conn = (crypto.randomUUID && crypto.randomUUID())
    || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  let enabled = true;
  let busy = false;

  function render() {
    btn.classList.toggle('is-on', enabled);
    btn.setAttribute('aria-pressed', String(enabled));
    if (label) label.textContent = enabled ? '关页停服：开' : '关页停服：关';
    btn.title = enabled
      ? '已开启：关闭最后一个页面后停止本地计算服务；点击改为后台常驻'
      : '已关闭：关闭页面后本地计算服务继续运行；点击开启关页停服';
  }

  function applyStatus(status) {
    if (!status || typeof status.close_on_leave !== 'boolean') return;
    enabled = status.close_on_leave;
    render();
  }

  const source = typeof EventSource !== 'undefined'
    ? new EventSource(lifecycleStreamUrl(conn))
    : null;
  if (source) source.onerror = () => {};

  window.addEventListener('pagehide', (event) => {
    if (event.persisted) return;
    source?.close();
    try { navigator.sendBeacon(lifecycleLeaveUrl(conn)); } catch { /* 关闭时尽力而为 */ }
  });

  const sync = () => { api.lifecycle().then(applyStatus).catch(() => {}); };
  window.addEventListener('focus', sync);

  btn.addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    btn.disabled = true;
    try {
      applyStatus(await api.setLifecycle(!enabled));
      toast(enabled ? '已开启：关闭页面后停止本地服务' : '已关闭：后台服务保持运行');
    } catch (err) {
      toast(err.message || '设置失败，请确认服务仍在运行');
    } finally {
      busy = false;
      btn.disabled = false;
    }
  });

  render();
  sync();
}

/* ---------------- 启动 ---------------- */

async function boot() {
  initLifecycle();
  try {
    META = await api.meta();
    U = new Units(META);
    $('#app-version').textContent = `v${META.app.version}`;
    const health = await api.health();
    const h = $('#health');
    h.textContent = `服务正常 · 数据 ${health.versions.data}`;
    h.classList.add('ok');
    const fv = $('#footer-versions');
    fv.textContent = `物性库 CoolProp ${health.versions.coolprop} · Python ${health.versions.python}`;

    buildUnitDrawer();
    initStatePanel().syncMedium();
    initDuctPanel();
    initWaterPanel();
    initLocalResPanel();
    initRefrigPanel();
    initCyclePanel();
    initMoistAirPanel();
    initSteamPanel();
    initConvertPanel();

    $$('.nav-item').forEach((b) => b.addEventListener('click', () => switchPanel(b.dataset.panel)));
    $$('[data-jump]').forEach((b) => b.addEventListener('click', () => {
      switchPanel(b.dataset.jump);
      if (b.dataset.media) {
        const mediaBtn = $(`#state-media .seg[data-medium="${b.dataset.media}"]`);
        if (mediaBtn) mediaBtn.click();
      }
    }));

    $('#btn-units').addEventListener('click', () => { $('#unit-drawer').hidden = false; });
    $('#btn-units-close').addEventListener('click', () => { $('#unit-drawer').hidden = true; });
    $('#btn-units-reset').addEventListener('click', () => {
      U.reset();
      buildUnitDrawer();
      const panel = panels[currentPanel];
      if (panel?.refresh) panel.refresh();
      toast('已恢复默认单位');
    });
    $('#btn-site').addEventListener('click', () => {
      document.body.classList.toggle('site-mode');
      const on = document.body.classList.contains('site-mode');
      localStorage.setItem('hvac.siteMode', on ? '1' : '0');
      $('#btn-site').textContent = on ? '退出现场模式' : '现场模式';
    });
    if (localStorage.getItem('hvac.siteMode') === '1') {
      document.body.classList.add('site-mode');
      $('#btn-site').textContent = '退出现场模式';
    }

    switchPanel('state');
  } catch (err) {
    const h = $('#health');
    h.textContent = '服务未连接';
    h.classList.add('bad');
    document.body.innerHTML = `<div style="padding:40px;font-family:system-ui">
      <h2>无法加载应用</h2>
      <p>${err.message || err}</p>
      <p>请确认计算服务已启动（开发态运行 <code>python backend/run.py</code>）。</p>
    </div>`;
  }
}

boot();