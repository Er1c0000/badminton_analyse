// 验收：击球标注视图（阶段 4 的参照）。在 doubles02 上标一拍、选击球人、标完、删除。
// 用 doubles02（测试专用素材，run_web_tests.sh 测前清空、测后还原）的第 4 分。
// 会写 labels/doubles02_hits.json，run_web_tests.sh 负责测前备份、测后还原。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const t = await launch();
const api = () => fetch(`http://localhost:${port}/api/doubles02/hits`).then(r => r.json());
const key = k => t.js(`document.dispatchEvent(new KeyboardEvent('keydown', { key: '${k}', bubbles: true }))`);
try {
  const h0 = (await api()).hits.length;
  await t.goto(`http://localhost:${port}/?video=doubles02&view=hits`, 3500);
  await t.js(`[...document.querySelectorAll('.rally')].filter(e => !e.classList.contains('deleted'))[3].click()`); await sleep(1200);
  const seg = await t.js(`(async () => { const r = await fetch('/api/doubles02/segments').then(r => r.json()); const s = r.segments.filter(s => !s.deleted)[3]; return [s.start_s, s.end_s]; })()`);
  const tm = seg[0] + 2.0;
  await t.js(`(() => { const v = document.getElementById('video'); v.pause(); v.currentTime = ${tm}; })()`); await sleep(1000);

  await key('h'); await sleep(1200);
  let d = await api();
  const hit = d.hits.find(h => Math.abs(h.t - tm) < 0.1);
  t.check('按 H 标一拍，自动保存，时间对齐到帧', d.hits.length === h0 + 1 && hit && Math.abs(hit.t * 30 - Math.round(hit.t * 30)) < 5e-3, hit ? `t=${hit.t} 帧 ${hit.frame}` : '没找到');

  await key('1'); await sleep(1200);
  d = await api();
  const h1 = d.hits.find(h => Math.abs(h.t - tm) < 0.1);
  t.check('按 1 设成近端 A，并记下 A 的球场位置', h1?.hitter === 'A' && Array.isArray(h1.pos), JSON.stringify(h1?.pos));
  const panel = await t.js(`document.getElementById('panelBody').textContent`);
  t.check('面板列出这一拍', /第 1 拍.*近端 A/.test(panel.replace(/\s+/g, ' ')), '');
  await t.js(`[...document.querySelectorAll('#layerToggles label')].find(l => l.textContent.includes('击球标注')).querySelector('input').click()`); await sleep(600);
  await t.shot('hits');

  await key('Enter'); await sleep(1200);
  d = await api();
  t.check('按 Enter 把这一分标成已标完', d.done_rallies.some(x => Math.abs(x - seg[0]) < 0.05), JSON.stringify(d.done_rallies));
  await key('Enter'); await sleep(1200);
  d = await api();
  t.check('再按 Enter 改回未标完', !d.done_rallies.some(x => Math.abs(x - seg[0]) < 0.05), '');

  // J / K 跳转：先跳离，再按 J 回到这一拍
  await t.js(`(() => { const v = document.getElementById('video'); v.currentTime = ${tm + 1.5}; })()`); await sleep(800);
  await key('j'); await sleep(800);
  const now = await t.js(`document.getElementById('video').currentTime`);
  t.check('按 J 跳到上一拍', Math.abs(now - h1.t) < 0.05, `${now.toFixed(3)} vs ${h1.t}`);

  await key('d'); await sleep(1200);
  d = await api();
  t.check('按 D 删掉这一拍', d.hits.length === h0, `${d.hits.length} 拍`);
  // 按 Y 导入这一分的自动检测结果
  const auto = await fetch(`http://localhost:${port}/api/doubles02/hits_auto`).then(r => r.json());
  const autoN = auto.hits.filter(a => a.t >= seg[0] - 0.05 && a.t <= seg[1] + 0.05).length;
  await key('y'); await sleep(1200);
  d = await api();
  const imported = d.hits.filter(h => h.src === 'auto' && h.t >= seg[0] - 0.05 && h.t <= seg[1] + 0.05).length;
  t.check('按 Y 导入这一分的自动结果，来源记为 auto', autoN > 0 && imported === autoN, `自动 ${autoN} 拍，导入 ${imported} 拍`);
  await t.shot('hits_auto');
  // 删掉导入的，恢复原样
  for (const h of d.hits.filter(h => h.src === 'auto')) {
    await t.js(`(() => { const v = document.getElementById('video'); v.currentTime = ${h.t}; })()`); await sleep(500);
    await key('d'); await sleep(700);
  }
  await sleep(800);
  t.check('逐个按 D 删掉导入的拍', (await api()).hits.length === h0, '');
  // 在片段视图按 1 不应该有反应（快捷键只在击球视图生效）
  await t.js(`[...document.querySelectorAll('#viewTabs button')].find(b => b.textContent.startsWith('片段')).click()`); await sleep(500);
  await key('h'); await sleep(1000);
  t.check('离开击球视图后 H 不再标拍', (await api()).hits.length === h0, '');
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
