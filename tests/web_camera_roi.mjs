// 验收：摄像机被碰动过的视频，每个机位段有自己的主场选区。
// run_web_tests.sh 会先给 doubles02 造一个两段的 camera.json（0–60 秒、70 秒–结束，60–70 秒在动），测完还原。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const t = await launch();
const title = () => t.js(`document.querySelector('#roiEditBar b').textContent`);
const seek = async s => { await t.js(`(() => { const v = document.getElementById('video'); v.pause(); v.currentTime = ${s}; })()`); await sleep(600); };
const editBtn = `[...document.querySelectorAll('#layerToggles button')].find(b => b.textContent === '编辑').click()`;
try {
  await t.goto(`http://localhost:${port}/?video=doubles02&view=segments`, 3500);
  const roi0 = await t.js(`fetch('/api/doubles02/roi').then(r => r.json())`);
  t.check('接口返回机位段', roi0.camera?.segments?.length === 2, JSON.stringify(roi0.camera?.segments?.map(s => [s.from_s, s.to_s])));

  await seek(65);
  await t.js(editBtn); await sleep(400);
  const toast = await t.js(`document.getElementById('toast').textContent`);
  t.check('摄像机在动的时刻不让编辑', toast.includes('摄像机在移动') && !(await t.js(`document.body.classList.contains('roi-editing')`)), toast);

  await seek(100);
  await t.js(editBtn); await sleep(400);
  const ttl = await title();
  t.check('第二段编辑时标明机位 2/2', ttl.includes('机位 2/2'), ttl);
  // 把顶点 0 往右下拖 30 像素
  const geo = await t.js(`(() => { const v = document.getElementById('video'); const r = v.getBoundingClientRect(); return { x: r.left, y: r.top, s: v.clientWidth / v.videoWidth }; })()`);
  const [vx, vy] = roi0.polygon_px[0];
  await t.drag(geo.x + vx * geo.s, geo.y + vy * geo.s, geo.x + vx * geo.s + 30, geo.y + vy * geo.s + 20);
  await t.js(`document.getElementById('roiSave').click()`); await sleep(800);
  const roi1 = await t.js(`fetch('/api/doubles02/roi').then(r => r.json())`);
  const seg2 = (roi1.camera_rois || []).find(r => Math.abs(r.from_s - 70) < 0.01);
  t.check('保存进第二段（camera_rois, from_s=70）', !!seg2 && seg2.polygon_px[0][0] > vx + 10, seg2 ? JSON.stringify(seg2.polygon_px[0]) : '没有');
  t.check('第一段选区没被改', JSON.stringify(roi1.polygon_px) === JSON.stringify(roi0.polygon_px));

  await seek(30);
  await t.js(editBtn); await sleep(400);
  const ttl1 = await title();
  const pts1 = await t.js(`(() => { /* 编辑态下画的是第一段的点 */ return document.body.classList.contains('roi-editing'); })()`);
  t.check('回到第一段编辑时标明机位 1/2', ttl1.includes('机位 1/2') && pts1, ttl1);
  await t.js(`document.getElementById('roiCancel').click()`); await sleep(300);
  await t.shot('camera_roi');
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
