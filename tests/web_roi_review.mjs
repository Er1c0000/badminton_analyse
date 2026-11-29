// 验收：主场选区手动编辑、“已核对到”合并。
// 用法：先 .\run.bat web --no-browser --port 8766，再 node tests/web_roi_review.mjs 8766
// 只在 doubles02 上写入。请用 bash tests/run_web_tests.sh 运行：它会备份用户文件、测完原样还原。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const B = `http://localhost:${port}`;
const t = await launch();
try {
  // ---- 已核对到：doubles01 只读检查 ----
  // “已核对到”是用户在推进的，不能写死，从接口读出来再判断
  await t.goto(`${B}/?video=doubles01&view=segments`, 3500);
  const merged = await t.js(`fetch('/api/doubles01/segments').then(r => r.json())`);
  const auto = await t.js(`fetch('/api/doubles01/segments?source=auto').then(r => r.json())`);
  const R = merged.reviewed_until, dur = merged.duration_s;
  const mmss = s => `${String(Math.floor(s / 60)).padStart(2, '0')}:${(s % 60).toFixed(1).padStart(4, '0')}`;
  const panel = await t.js(`document.getElementById('panelBody').innerText`);
  t.check(`面板显示已核对到 ${mmss(R)}`, panel.includes('已核对到') && panel.includes(mmss(R)), panel.match(/已核对到[^\n]*/)?.[0]);
  const editedAfter = merged.segments.filter(s => s.start_s >= R && s.source === 'manual');
  const overlapsEdited = s => editedAfter.some(m => s.start_s < m.end_s && m.start_s < s.end_s);
  const after = merged.segments.filter(s => s.start_s >= R && s.source !== 'manual');
  const autoAfter = auto.segments.filter(s => s.start_s >= R && !overlapsEdited(s));
  t.check('核对范围之后用最新自动结果', after.length === autoAfter.length && after.every((s, i) => s.start_s === autoAfter[i].start_s),
    `合并 ${after.length} 条，自动 ${autoAfter.length} 条（另有人工改过的 ${editedAfter.length} 条）`);
  const reviewed = merged.segments.filter(s => s.start_s < R);
  t.check('核对范围之前用标注文件里的回合', reviewed.length > 0 && merged.sources.some(p => p.startsWith('labels/')),
    `${reviewed.length} 条，来源 ${merged.sources.join(' + ')}`);
  const bar = await t.js(`(() => { const c = document.getElementById('timeline'); const d = c.getContext('2d').getImageData(0, 1, c.width, 2).data; let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i+2] > 200 && d[i] < 120) n++; return n / (c.width * 2); })()`);
  const want = R / dur;
  t.check('时间轴上方画出已核对范围（蓝线）', Math.abs(bar - want) < 0.05, `蓝线占宽度 ${(bar * 100).toFixed(0)}%（应约 ${(want * 100).toFixed(0)}%）`);

  // ---- 选区编辑：doubles02 ----
  await t.goto(`${B}/?video=doubles02&view=segments`, 3500);
  // ---- 叠加层必须一直贴着视频：布局变化（面板加宽、切视图）后再比一次位置 ----
  const aligned = () => t.js(`(() => { const a = document.getElementById('overlay').getBoundingClientRect(), b = document.getElementById('video').getBoundingClientRect();
    return Math.max(Math.abs(a.left - b.left), Math.abs(a.top - b.top), Math.abs(a.width - b.width), Math.abs(a.height - b.height)); })()`);
  await t.js(`document.getElementById('video').pause()`);
  const offs = [];
  for (const step of [`document.getElementById('panelWide').click()`, `document.getElementById('panelWide').click()`,
                      `[...document.querySelectorAll('#viewTabs button')].find(b => b.textContent.startsWith('信号')).click()`,
                      `[...document.querySelectorAll('#viewTabs button')].find(b => b.textContent.startsWith('片段')).click()`]) {
    await t.js(step); await sleep(500);
    offs.push(await aligned());
  }
  t.check('布局变化后叠加层仍贴着视频', Math.max(...offs) <= 1, `各次偏差 ${offs.map(v => v.toFixed(1)).join(' / ')} 像素`);
  const before = await t.js(`fetch('/api/doubles02/roi').then(r => r.json()).then(j => j.polygon_px)`);
  await t.js(`[...document.querySelectorAll('#layerToggles button')].find(b => b.textContent === '编辑').click()`);
  await sleep(800);
  const editing = await t.js(`document.body.classList.contains('roi-editing')`);
  t.check('点“编辑”进入编辑模式', editing);
  await t.shot('roi_01_editing');
  // 顶点 1 的屏幕坐标
  const geo = await t.js(`(() => { const v = document.getElementById('video'); const r = v.getBoundingClientRect(); return { x: r.left, y: r.top, s: v.clientWidth / v.videoWidth }; })()`);
  const [vx, vy] = before[1];
  const sx = geo.x + vx * geo.s, sy = geo.y + vy * geo.s;
  await t.drag(sx, sy, sx + 40, sy + 30);
  await sleep(300);
  // 双击第 0、1 个顶点之间的边的中点 → 加点
  const p0 = before[0], p1m = [vx + 40 / geo.s, vy + 30 / geo.s];
  const mx = geo.x + (p0[0] + p1m[0]) / 2 * geo.s, my = geo.y + (p0[1] + p1m[1]) / 2 * geo.s;
  await t.mouse('mousePressed', mx, my, { clickCount: 1 }); await t.mouse('mouseReleased', mx, my, { clickCount: 1 });
  await t.mouse('mousePressed', mx, my, { clickCount: 2 }); await t.mouse('mouseReleased', mx, my, { clickCount: 2 });
  await sleep(300);
  // 右键删除最后一个顶点
  const last = before[before.length - 1];
  const lx = geo.x + last[0] * geo.s, ly = geo.y + last[1] * geo.s;
  await t.mouse('mousePressed', lx, ly, { button: 'right' }); await t.mouse('mouseReleased', lx, ly, { button: 'right' });
  await sleep(300);
  await t.shot('roi_02_edited');
  await t.js(`document.getElementById('roiSave').click()`);
  await sleep(800);
  const afterRoi = await t.js(`fetch('/api/doubles02/roi').then(r => r.json())`);
  const moved = afterRoi.polygon_px.find(([x, y]) => Math.abs(x - (vx + 40 / geo.s)) < 3 && Math.abs(y - (vy + 30 / geo.s)) < 3);
  t.check('拖动顶点并保存', !!moved, `原 (${vx}, ${vy}) → ${moved ? `(${moved[0]}, ${moved[1]})` : '没找到'}`);
  t.check('双击加点、右键删点', afterRoi.polygon_px.length === before.length, `顶点数 ${before.length} → 加 1 删 1 → ${afterRoi.polygon_px.length}`);
  t.check('删掉的是最后一个顶点', !afterRoi.polygon_px.some(([x, y]) => x === last[0] && y === last[1]));
  t.check('记录了手动编辑', afterRoi.edited_by === 'manual (workbench)' && !!afterRoi.edited, afterRoi.edited);
  t.check('保存后退出编辑模式', !(await t.js(`document.body.classList.contains('roi-editing')`)));
  const toastTxt = await t.js(`document.getElementById('toast').textContent`);
  t.check('提示需要重新切割', toastTxt.includes('segment'), toastTxt);

  // 取消不改动
  await t.js(`[...document.querySelectorAll('#layerToggles button')].find(b => b.textContent === '编辑').click()`); await sleep(300);
  await t.drag(geo.x + afterRoi.polygon_px[0][0] * geo.s, geo.y + afterRoi.polygon_px[0][1] * geo.s, geo.x + 10, geo.y + 10);
  await t.js(`document.getElementById('roiCancel').click()`); await sleep(500);
  const afterCancel = await t.js(`fetch('/api/doubles02/roi').then(r => r.json()).then(j => j.polygon_px)`);
  t.check('取消编辑不保存', JSON.stringify(afterCancel) === JSON.stringify(afterRoi.polygon_px));

  // ---- R 设置已核对到，S 保存（doubles02） ----
  await t.js(`document.getElementById('video').pause(); document.getElementById('video').currentTime = 40`); await sleep(600);
  await t.key('r'); await sleep(200); await t.key('s'); await sleep(800);
  const saved = await t.js(`fetch('/api/doubles02/segments').then(r => r.json())`);
  t.check('R + S 保存已核对到', Math.abs(saved.reviewed_until - 40) < 0.2, `reviewed_until=${saved.reviewed_until}`);
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
