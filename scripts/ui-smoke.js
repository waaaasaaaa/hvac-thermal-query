/* 浏览器验收脚本：逐面板操作、截图、捕获控制台错误。
   运行：NODE_PATH=C:/Users/liang/.dsh/tools/playwright/node_modules node scripts/ui-smoke.js */
const { chromium } = require('playwright');
const path = require('path');
const fs = require('fs');

const BASE = process.env.BASE_URL || 'http://127.0.0.1:8765/';
const OUT = path.join(__dirname, 'shots');
fs.mkdirSync(OUT, { recursive: true });

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text()}`); });
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));

  const log = (k, v) => console.log(`${k.padEnd(22)} ${v}`);
  // 页面保持一条 SSE 存活连接，不能用 networkidle 等待
  await page.goto(BASE, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(700);

  log('title', await page.title());
  log('health', (await page.textContent('#health')).trim());
  log('state cards', await page.locator('#panel-state .card').count());
  log('state first', (await page.locator('#panel-state .card .v').first().innerText()).replace(/\s+/g, ' '));
  await page.screenshot({ path: path.join(OUT, '01-state.png'), fullPage: true });

  // 风系统
  await page.click('.nav-item[data-panel="duct"]');
  await page.fill('#duct-q', '10000');
  await page.fill('#duct-v', '6');
  await page.waitForTimeout(700);
  log('duct selected', await page.locator('#duct-results .card .v').first().innerText());
  log('duct cards', await page.locator('#duct-results .card').count());
  log('duct table rows', await page.locator('#duct-results tbody tr').count());
  await page.screenshot({ path: path.join(OUT, '02-duct.png'), fullPage: true });

  // 水系统
  await page.click('.nav-item[data-panel="water"]');
  await page.fill('#wf-q', '100');
  await page.fill('#wf-dt', '5');
  await page.waitForTimeout(700);
  log('water G', await page.locator('#wf-results .card').nth(1).innerText());
  await page.screenshot({ path: path.join(OUT, '03-water.png'), fullPage: true });

  // 水系统管径
  await page.click('#water-mode .seg[data-mode="pipe"]');
  await page.fill('#wp-q', '17.2');
  await page.fill('#wp-v', '2');
  await page.waitForTimeout(700);
  log('pipe selected', await page.locator('#wp-results .card .v').first().innerText());
  await page.screenshot({ path: path.join(OUT, '04-pipe.png'), fullPage: true });

  // 制冷剂
  await page.click('.nav-item[data-panel="refrig"]');
  await page.fill('#rs-value', '0');
  await page.waitForTimeout(700);
  log('refrig cards', await page.locator('#rs-results .card').count());
  log('refrig t', await page.locator('#rs-results .card .v').first().innerText());
  await page.screenshot({ path: path.join(OUT, '05-refrig.png'), fullPage: true });

  // 制冷剂 P-T 表
  await page.click('#refrig-mode .seg[data-mode="table"]');
  await page.fill('#rtab-start', '-40');
  await page.fill('#rtab-end', '10');
  await page.fill('#rtab-step', '5');
  await page.waitForTimeout(800);
  log('pt rows', await page.locator('#rtab-results tbody tr').count());
  await page.screenshot({ path: path.join(OUT, '06-pt-table.png'), fullPage: true });

  // 湿空气
  await page.click('.nav-item[data-panel="moistair"]');
  await page.waitForTimeout(700);
  log('ma cards', await page.locator('#ma-results .card').count());
  log('ma w', await page.locator('#ma-results .card').nth(4).innerText());
  await page.screenshot({ path: path.join(OUT, '07-moistair.png'), fullPage: true });

  // 单位换算
  await page.click('.nav-item[data-panel="convert"]');
  await page.selectOption('#cv-quantity', 'power');
  await page.waitForTimeout(300);
  await page.selectOption('#cv-from', 'RT');
  await page.selectOption('#cv-to', 'kW');
  await page.fill('#cv-value', '1');
  await page.waitForTimeout(600);
  log('convert 1RT', await page.locator('#cv-results .card .v').first().innerText());
  await page.screenshot({ path: path.join(OUT, '08-convert.png'), fullPage: true });

  // 状态点：切到制冷剂
  await page.click('.nav-item[data-panel="state"]');
  await page.click('#state-media .seg[data-medium="refrigerant"]');
  await page.waitForTimeout(700);
  log('state refrig cards', await page.locator('#state-results .card').count());
  await page.selectOption('#state-fluid', 'R410A');
  await page.waitForTimeout(600);
  log('state R410A phase', await page.locator('#state-results .result-head .badge').nth(1).innerText());
  await page.screenshot({ path: path.join(OUT, '09-state-refrig.png'), fullPage: true });

  // 蒸汽
  await page.click('#state-media .seg[data-medium="steam"]');
  await page.waitForTimeout(700);
  log('state steam cards', await page.locator('#state-results .card').count());
  await page.screenshot({ path: path.join(OUT, '10-state-steam.png'), fullPage: true });

  // 单位抽屉：压力改 MPa
  await page.click('#btn-units');
  await page.waitForTimeout(200);
  log('drawer rows', await page.locator('#unit-drawer-body .drawer-row').count());
  const pressureRow = page.locator('#unit-drawer-body .drawer-row', { hasText: '压力' }).first();
  await pressureRow.locator('select').selectOption('MPa');
  await page.waitForTimeout(500);
  log('steam P card', (await page.locator('#state-results .card .v').first().innerText()).replace(/\s+/g, ' '));
  await page.click('#btn-units-close');

  // 现场模式
  await page.click('#btn-site');
  await page.waitForTimeout(300);
  log('site mode', await page.evaluate(() => document.body.classList.contains('site-mode')));
  await page.screenshot({ path: path.join(OUT, '11-site-mode.png'), fullPage: true });
  await page.click('#btn-site');

  // 制冷循环
  await page.click('.nav-item[data-panel="cycle"]');
  await page.waitForTimeout(900);
  log('cycle cards', await page.locator('#cy-results .card').count());
  log('cycle points rows', await page.locator('#cy-results tbody tr').count());
  await page.screenshot({ path: path.join(OUT, '12-cycle.png'), fullPage: true });

  // 回热循环 + 状态点指定（吸气温度）
  await page.click('#cy-type .seg[data-cycle="regenerator"]');
  await page.waitForTimeout(900);
  log('cycle regen rows', await page.locator('#cy-results tbody tr').count());
  await page.selectOption('#cy-ov-suction', 't');
  await page.fill('#cy-ov-suction-t', '15');
  await page.waitForTimeout(900);
  log('cycle override cards', await page.locator('#cy-results .card').count());
  await page.screenshot({ path: path.join(OUT, '12b-cycle-regen.png'), fullPage: true });

  // 双级压缩（中间完全冷却）
  await page.click('#cy-type .seg[data-cycle="two_stage_complete"]');
  await page.waitForTimeout(900);
  log('cycle 2stage rows', await page.locator('#cy-results tbody tr').count());
  log('cycle 2stage cards', await page.locator('#cy-results .card').count());
  await page.screenshot({ path: path.join(OUT, '12c-cycle-2stage.png'), fullPage: true });

  // 复叠式（R404A + R134a）
  await page.click('#cy-type .seg[data-cycle="cascade"]');
  await page.selectOption('#cy-fluid', 'R404A');
  await page.waitForTimeout(900);
  log('cascade rows', await page.locator('#cy-results tbody tr').count());
  log('cascade cards', await page.locator('#cy-results .card').count());
  await page.screenshot({ path: path.join(OUT, '12d-cycle-cascade.png'), fullPage: true });
  await page.selectOption('#cy-fluid', 'R134a');

  // 错误提示（非法输入）
  await page.click('.nav-item[data-panel="state"]');
  await page.click('#state-media .seg[data-medium="moist_air"]');
  await page.waitForTimeout(400);
  const tInput = page.locator('#state-fields input').first();
  await tInput.fill('300');
  await page.waitForTimeout(800);
  log('error shown', await page.locator('#state-errors').evaluate((n) => n.classList.contains('show')));
  log('error text', (await page.locator('#state-errors').innerText()).replace(/\s+/g, ' ').slice(0, 60));
  await page.screenshot({ path: path.join(OUT, '13-error.png'), fullPage: true });

  // 蒸汽表
  await page.click('.nav-item[data-panel="steam"]');
  await page.waitForTimeout(700);
  log('steam point cards', await page.locator('#st-results .card').count());
  log('steam ts', (await page.locator('#st-results .card').nth(1).innerText()).replace(/\s+/g, ' '));
  await page.click('#steam-mode .seg[data-mode="table"]');
  await page.waitForTimeout(900);
  log('steam table rows', await page.locator('#stab-results tbody tr').count());
  await page.screenshot({ path: path.join(OUT, '14-steam.png'), fullPage: true });

  // 局部阻力：突扩锚点（Q=3600 m3/h=1 m3/s，d1=400、d2=566 mm → ζ≈0.25，Z≈9.53 Pa）
  await page.click('.nav-item[data-panel="localres"]');
  await page.waitForTimeout(300);
  log('lr sigma hidden', await page.locator('#lr-sigma-wrap').isHidden());
  log('lr k hidden', await page.locator('#lr-k-wrap').isHidden());
  await page.fill('#lr-q', '3600');
  await page.fill('#lr-s1-d', '400');
  await page.fill('#lr-s2-d', '566');
  await page.waitForTimeout(800);
  log('lr Z', (await page.locator('#lr-results .card').first().innerText()).replace(/\s+/g, ' '));
  log('lr zeta card', (await page.locator('#lr-results .card').nth(1).innerText()).replace(/\s+/g, ' '));
  log('lr cards', await page.locator('#lr-results .card').count());
  log('lr source', (await page.locator('#lr-results .lr-source').innerText()).replace(/\s+/g, ' '));
  await page.click('#lr-actions button');
  await page.waitForTimeout(200);
  log('lr list rows', await page.locator('#lr-list-tbody tr').count());

  // 突缩：先清 d2 再换方向（必填不齐时前端不发请求，避免方向不符 422），σ 显现且默认 0.62（可改）
  await page.fill('#lr-s2-d', '');
  await page.fill('#lr-s1-d', '566');
  await page.click('#lr-fitting .seg[data-fitting="sudden_contraction"]');
  await page.waitForTimeout(300);
  log('lr sigma visible', await page.locator('#lr-sigma-wrap').isVisible());
  log('lr sigma default', await page.locator('#lr-sigma').inputValue());
  await page.fill('#lr-s2-d', '400');
  await page.waitForTimeout(800);
  log('lr sc Z', (await page.locator('#lr-results .card').first().innerText()).replace(/\s+/g, ' '));

  // 渐扩：K 必填——未填不出结果，填 0.8 后 Z = 0.8 × 突扩
  await page.fill('#lr-s2-d', '');
  await page.fill('#lr-s1-d', '400');
  await page.click('#lr-fitting .seg[data-fitting="gradual_expansion"]');
  await page.waitForTimeout(300);
  log('lr k visible', await page.locator('#lr-k-wrap').isVisible());
  log('lr cards before K', await page.locator('#lr-results .card').count());
  await page.fill('#lr-s2-d', '566');
  await page.fill('#lr-k', '0.8');
  await page.waitForTimeout(800);
  log('lr grad Z', (await page.locator('#lr-results .card').first().innerText()).replace(/\s+/g, ' '));

  // 自定义构件：ζ=1.5 + 出处 + 基准断面2
  await page.click('#lr-fitting .seg[data-fitting="custom"]');
  await page.waitForTimeout(300);
  log('lr zeta visible', await page.locator('#lr-zeta-wrap').isVisible());
  log('lr ref visible', await page.locator('#lr-ref-wrap').isVisible());
  await page.fill('#lr-zeta', '1.5');
  await page.fill('#lr-source', '手册附录B 表B-2');
  await page.selectOption('#lr-ref', 'section2');
  await page.waitForTimeout(800);
  log('lr custom Z', (await page.locator('#lr-results .card').first().innerText()).replace(/\s+/g, ' '));
  log('lr custom ref', (await page.locator('#lr-results .card').last().innerText()).replace(/\s+/g, ' '));
  await page.screenshot({ path: path.join(OUT, '18-localres.png'), fullPage: true });

  // 清单加行与合计（仅累加 ΔP）
  await page.click('#lr-actions button');
  await page.waitForTimeout(200);
  log('lr list rows', await page.locator('#lr-list-tbody tr').count());
  log('lr list total', (await page.locator('#lr-list-total').innerText()).replace(/\s+/g, ' '));
  await page.screenshot({ path: path.join(OUT, '18b-localres-list.png'), fullPage: true });

  // 删行：删除第一行（突扩），合计应只剩自定义行
  await page.click('#lr-list-tbody tr:first-child button');
  await page.waitForTimeout(200);
  log('lr list rows after del', await page.locator('#lr-list-tbody tr').count());
  log('lr list total after del', (await page.locator('#lr-list-total').innerText()).replace(/\s+/g, ' '));

  log('console errors', errors.length);
  for (const e of errors) console.log('  ', e);
  await browser.close();
  if (errors.length) process.exitCode = 1;
})();