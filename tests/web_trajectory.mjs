// 使用 doubles02 的现有追球结果，固定分段由测试运行器写入并还原。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const base = `http://localhost:${port}`;
const t = await launch({ outDir: 'working/test/trajectory-browser', port: 9449 });
try {
  const response = await fetch(`${base}/api/doubles02/trajectory?start=0&end=12`);
  if (!response.ok) throw new Error(`轨迹接口失败 ${response.status}`);
  const { points, summary } = await response.json();
  const frame = n => points.find(p => p.frame === n);
  t.check('区间按原片帧号和时间戳返回', points.length === 360 && frame(1)?.t === 0.0333125 && points.every(p => p.t < 12));
  t.check('检出、插值、缺失分开计数', summary.detected === 347 && summary.interpolated === 3 && summary.missing === 10);
  t.check('突跳、缺失和恢复出点均有正确断线', frame(8)?.jump === true && frame(8).link === false && frame(230)?.source === 'missing' && frame(230).x === null && frame(240)?.link === false);
  const invalid = await fetch(`${base}/api/doubles02/trajectory?start=12&end=0`);
  t.check('逆序窗口返回 400', invalid.status === 400);
  t.check('省略模式时沿用原始轨迹', (await fetch(`${base}/api/doubles02/trajectory?start=0&end=12`).then(r => r.json())).mode === 'raw');

  // 第二分已确认但只有一拍，不足以证明任何拍间轨迹；第一分保留未确认状态。
  const fixture = { fps: 30, done_rallies: [14], hits: [
    { t: 14.5, frame: 435, hitter: 'A', pos: [4, 2], src: 'manual' },
  ] };
  const saved = await fetch(`${base}/api/doubles02/hits`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(fixture) });
  if (!saved.ok) throw new Error(`保存测试击球失败 ${saved.status}`);
  const confirmed = await fetch(`${base}/api/doubles02/trajectory?start=14&end=26&mode=auto`).then(r => r.json());
  const raw = await fetch(`${base}/api/doubles02/trajectory?start=14&end=26&mode=raw`).then(r => r.json());
  t.check('已确认回合默认提供本场候选', confirmed.mode === 'confirmed' && confirmed.confirmed_available === true);
  t.check('缺乏拍间证据时逐帧留空', confirmed.points.length > 0 && confirmed.points.every(p => p.source === 'missing' && p.x === null && p.y === null && !p.link));
  t.check('显式原始模式仍保留检出点', raw.mode === 'raw' && raw.confirmed_available === true && raw.points.some(p => p.source === 'detected'));

  await t.goto(`${base}/?video=doubles02&view=shuttle`, 4000);
  // 初始帧 0 可能自动选中第一分；在两分间隙固定无选中状态。
  await t.js(`(async () => { const video = document.getElementById('video'); video.pause(); video.currentTime = 13; const { segs } = await import('/static/js/segments.js'); segs.setCur(-1); })()`);
  await sleep(500);
  t.check('进入轨迹视图时提示选择回合', await t.js(`document.getElementById('panelBody').textContent.includes('没有选中的一分')`));
  await t.js(`(() => { document.querySelector('.rally:not(.deleted)').click(); document.getElementById('video').pause(); })()`);
  await sleep(1400);
  const summaryText = await t.js(`document.querySelector('.trajectory-summary')?.textContent`);
  t.check('当前回合显示三类帧数及跳变', /检出 347.*插值 3.*缺失 10.*跳变 [1-9]/.test(summaryText), summaryText);

  await t.js(`document.querySelector('[data-trajectory-mode="all"]').click()`);
  const drawn = await t.js(`(() => { const canvas = document.getElementById('overlay'); const rgba = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data; return rgba.some((v, i) => i % 4 === 3 && v > 0); })()`);
  t.check('本分全部在原片画布上绘制轨迹', drawn);
  await t.js(`document.querySelector('button[data-trajectory-frame="230"]').click()`);
  await sleep(900);
  const current = await t.js(`({ t: document.getElementById('video').currentTime, label: document.querySelector('.trajectory-current')?.textContent })`);
  t.check('点击缺失跳到对应原片帧', Math.abs(current.t - frame(230).t) < 0.04 && /230.*缺失/.test(current.label), current.label);
  await t.js(`document.querySelectorAll('.rally:not(.deleted)')[1].click()`);
  await sleep(1400);
  const modeState = () => t.js(`(() => ({ auto: document.querySelector('[data-trajectory-source="auto"]')?.classList.contains('on'), raw: document.querySelector('[data-trajectory-source="raw"]')?.classList.contains('on'), summary: document.querySelector('.trajectory-summary')?.textContent }))()`);
  let mode = await modeState();
  t.check('已确认回合默认显示本场候选并留空', mode.auto && /留白/.test(mode.summary), JSON.stringify(mode));
  await t.js(`document.querySelector('[data-trajectory-source="raw"]').click()`);
  await sleep(1200);
  mode = await modeState();
  t.check('可切换到原始轨迹', mode.raw && /检出 [1-9]/.test(mode.summary), JSON.stringify(mode));
  await t.js(`document.querySelector('[data-trajectory-source="auto"]').click()`);
  await sleep(1200);
  mode = await modeState();
  t.check('可切回本场候选', mode.auto && /留白/.test(mode.summary), JSON.stringify(mode));
  await t.js(`document.querySelector('[data-trajectory-source="raw"]').click()`);
  await sleep(1200);
  await t.js(`document.querySelectorAll('.rally:not(.deleted)')[0].click()`);
  await sleep(1200);
  await t.js(`document.querySelectorAll('.rally:not(.deleted)')[1].click()`);
  await sleep(1200);
  mode = await modeState();
  t.check('切换回合后恢复本场候选', mode.auto, JSON.stringify(mode));
  await t.js(`document.getElementById('video').pause()`);
  await t.shot('trajectory');
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
