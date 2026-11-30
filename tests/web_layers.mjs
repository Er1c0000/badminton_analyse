// 验收：叠加图层“人框”和“球”（只读，不改任何文件），用 doubles03（有检测、球追踪、场地标定）。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const t = await launch();
const countColor = test => t.js(`(() => { const c = document.getElementById('overlay'); const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i+3] > 0 && (${test})) n++; return n; })()`);
try {
  const t0 = Date.now();
  const P = await (await fetch(`http://localhost:${port}/api/doubles03/frames/persons`)).json();
  const S = await (await fetch(`http://localhost:${port}/api/doubles03/frames/shuttle`)).json();
  t.check('接口返回人框和球数据', P.t?.length > 10000 && S.x?.length > 40000, `${P.t?.length} 个采样时刻，${S.x?.length} 帧球数据，首次加载 ${Date.now() - t0} 毫秒`);

  await t.goto(`http://localhost:${port}/?video=doubles03&view=segments`, 3500);
  // 找一个球被检出的时刻
  const k = [...S.s].findIndex((c, i) => i > 30 * 60 && c === 'd' && S.s[i - 1] === 'd');
  const ts = S.t0 + k / S.fps;
  await t.js(`(() => { const v = document.getElementById('video'); v.pause(); v.currentTime = ${ts}; })()`); await sleep(700);
  for (const name of ['人框', '球']) {
    await t.js(`[...document.querySelectorAll('#layerToggles label')].find(l => l.textContent.includes('${name}')).querySelector('input').click()`);
  }
  await sleep(1500);
  const green = await countColor('d[i+1] > 200 && d[i] < 120 && d[i+2] < 160');
  const yellow = await countColor('d[i] > 230 && d[i+1] > 190 && d[i+2] < 120');
  t.check('人框图层：画出了主场内（绿色）的人', green > 200, `绿色像素 ${green}`);
  t.check('球图层：画出了球（黄色）', yellow > 20, `黄色像素 ${yellow}，时刻 ${ts.toFixed(2)} 秒`);
  // 近端 A/B 图层：跳到第 20 分中间，打开图层，应该画出蓝色（A）和青绿色（B）的框
  const seg = await t.js(`(async () => { const r = await fetch('/api/doubles03/segments').then(r => r.json()); const s = r.segments.filter(s => !s.deleted)[19]; return (s.start_s + s.end_s) / 2; })()`);
  await t.js(`(() => { const v = document.getElementById('video'); v.currentTime = ${seg}; })()`); await sleep(700);
  await t.js(`[...document.querySelectorAll('#layerToggles label')].find(l => l.textContent.includes('近端 A/B')).querySelector('input').click()`); await sleep(1200);
  const nA = await countColor('Math.abs(d[i]-0x39) < 14 && Math.abs(d[i+1]-0x87) < 14 && Math.abs(d[i+2]-0xe5) < 14');
  const nB = await countColor('Math.abs(d[i]-0x19) < 14 && Math.abs(d[i+1]-0x9e) < 14 && Math.abs(d[i+2]-0x70) < 14');
  t.check('近端 A/B 图层：画出 A（蓝）、B（青绿）两个框', nA > 100 && nB > 100, `A 色像素 ${nA}，B 色像素 ${nB}`);
  await t.shot('layers');
  // 播放时不卡：播 2 秒，看视频时间是否正常前进
  const a = await t.js(`document.getElementById('video').currentTime`);
  await t.js(`document.querySelector('[data-mode=all]').click(); document.getElementById('video').play()`); await sleep(2000);
  const b = await t.js(`(() => { const v = document.getElementById('video'); v.pause(); return v.currentTime; })()`);
  t.check('开着两个图层播放 2 秒，视频正常前进', b - a > 1.5, `前进了 ${(b - a).toFixed(2)} 秒`);
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
