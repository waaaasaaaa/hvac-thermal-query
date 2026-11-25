/* 单位注册表：换算系数全部来自 /api/v1/meta（FE-01 / BE-06），前端不写死任何换算常数。 */

const LS_KEY = 'hvac.displayUnits.v1';

export function fmtNumber(value, sig = 6) {
  if (value === null || value === undefined) return '—';
  const v = Number(value);
  if (!Number.isFinite(v)) return '—';
  if (v === 0) return '0';
  const abs = Math.abs(v);
  if (abs >= 1e7 || abs < 1e-4) return v.toExponential(4);
  let s = v.toPrecision(sig);
  if (s.includes('e')) return s;
  if (s.includes('.')) s = s.replace(/0+$/, '').replace(/\.$/, '');
  return s;
}

export class Units {
  constructor(meta) {
    this.table = meta.units || {};
    this.prefs = {};
    try {
      this.prefs = JSON.parse(localStorage.getItem(LS_KEY) || '{}') || {};
    } catch { this.prefs = {}; }
  }

  quantities() { return Object.keys(this.table); }

  has(quantity) { return Boolean(this.table[quantity]); }

  label(quantity) { return this.table[quantity]?.label || quantity; }

  list(quantity) { return this.table[quantity]?.units || []; }

  unit(quantity, name) {
    return this.list(quantity).find((u) => u.unit === name) || null;
  }

  display(quantity) {
    const pref = this.prefs[quantity];
    if (pref && this.unit(quantity, pref)) return pref;
    return this.table[quantity]?.default || this.list(quantity)[0]?.unit;
  }

  symbol(quantity) {
    const u = this.unit(quantity, this.display(quantity));
    return u?.symbol || u?.unit || '';
  }

  set(quantity, unitName) {
    if (!this.unit(quantity, unitName)) return;
    this.prefs[quantity] = unitName;
    try { localStorage.setItem(LS_KEY, JSON.stringify(this.prefs)); } catch { /* 忽略存储失败 */ }
  }

  reset() {
    this.prefs = {};
    try { localStorage.removeItem(LS_KEY); } catch { /* 忽略 */ }
  }

  toSI(value, quantity, unitName = null) {
    const u = this.unit(quantity, unitName || this.display(quantity));
    if (!u) return Number(value);
    return Number(value) * u.scale + u.offset;
  }

  fromSI(value, quantity, unitName = null) {
    const u = this.unit(quantity, unitName || this.display(quantity));
    if (!u) return Number(value);
    return (Number(value) - u.offset) / u.scale;
  }

  /* 结果展示：SI 值 → 当前显示单位的数值与符号 */
  show(value, quantity) {
    if (value === null || value === undefined) return { text: '—', unit: '' };
    if (!this.has(quantity)) return { text: fmtNumber(value), unit: '' };
    const name = this.display(quantity);
    return { text: fmtNumber(this.fromSI(value, quantity, name)), unit: this.symbol(quantity) };
  }
}