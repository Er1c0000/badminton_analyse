// W1 工作台验收：用 Chrome DevTools Protocol 驱动无界面 Chrome。
// 用法：先 .\run.bat web --no-browser --port 8766，再 node tests/web_w1.mjs 8766 working/test
// 注意：会在 doubles02 上测保存，测完删除 labels/doubles02_segments.json；不会保存 doubles01。
import { spawn } from 'node:child_process';
import { writeFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const [,, appPort = '8766', outDir = 'working/test'] = process.argv;
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const DBG = 9333;
mkdirSync(outDir, { recursive: true });

const chrome = spawn(CHROME, [
  '--headless=new', `--remote-debugging-port=${DBG}`, `--user-data-dir=${resolve(outDir, 'chrome-profile')}`,
  '--autoplay-policy=no-user-gesture-required', '--window-size=1600,900', '--mute-audio', 'about:blank',
], { stdio: 'ignore' });

const sleep = ms => new Promise(r => setTimeout(r, ms));
let ws, id = 0; const pending = new Map();
async function connect() {
  for (let i = 0; i < 80; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${DBG}/json/list`)).json();
      const page = list.find(t => t.type === 'page');
      if (page) { ws = new WebSocket(page.webSocketDebuggerUrl); break; }
    } catch {}
    await sleep(500);
  }
  await new Promise(r => ws.addEventListener('open', r, { once: true }));
  ws.addEventListener('message', ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
    if (m.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(m.params.type))
      console.log('  [console]', m.params.args.map(a => a.value ?? a.description).join(' '));
    if (m.method === 'Runtime.exceptionThrown') console.log('  [exception]', m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
  });
}
function send(method, params = {}) {
  return new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
}
async function js(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || 'eval error');
  return r.result.result.value;
}
async function key(k, code = k) {
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code });
}
async function shot(name) {
  const r = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, 'base64'));
}
const results = [];
function check(name, ok, detail = '') { results.push({ name, ok, detail }); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  — ' + detail : ''}`); }
const snap = () => js(`({
  t: document.getElementById('video').currentTime, paused: document.getElementById('video').paused,
  ready: document.getElementById('video').readyState, dur: document.getElementById('video').duration,
  rallies: document.querySelectorAll('.rally').length, cur: [...document.querySelectorAll('.rally')].findIndex(e => e.classList.contains('cur')),
  badge: document.getElementById('badge').textContent, side: document.getElementById('sideSum').textContent,
  status: document.getElementById('status').textContent, title: document.getElementById('panelTitle').textContent,
  panel: document.getElementById('panelBody').innerText.slice(0, 120), url: location.search,
})`);
const segOf = i => js(`fetch('/api/' + new URLSearchParams(location.search).get('video') + '/segments').then(r => r.json()).then(d => d.segments.filter(s => !s.deleted).sort((a,b)=>a.start_s-b.start_s)[${i}])`);

try {
  await connect();
  await send('Runtime.enable'); await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: 1600, height: 900, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: `http://localhost:${appPort}/?video=doubles01&view=segments` });
  await sleep(3500);
  let s = await snap();
  check('页面加载，视频可播放', s.ready >= 1 && s.dur > 1000, `readyState=${s.ready} 时长=${s.dur?.toFixed(1)}`);
  check('回合列表已加载', s.rallies > 50, `${s.rallies} 条；${s.side}`);
  check('加载的是人工修正文件', s.status.includes('labels/doubles01_segments.json'), s.status);
  await shot('w1_01_loaded');

  // 点击第 3 分 → 跳到起点并播放
  const seg2 = await segOf(2);
  await js(`[...document.querySelectorAll('.rally')].filter(e => !e.classList.contains('deleted'))[2].click()`);
  await sleep(1200);
  s = await snap();
  check('点击回合：跳到起点并播放', !s.paused && s.t >= seg2.start_s - 0.05 && s.t < seg2.start_s + 2, `起点 ${seg2.start_s}，当前 ${s.t.toFixed(2)}`);
  check('左上角显示第几分', s.badge.startsWith('第 3 分'), s.badge);

  // 连播：放到当前一分结尾前 0.4 秒，应自动跳到下一分
  const seg3 = await segOf(3);
  await js(`document.getElementById('video').currentTime = ${seg2.end_s - 0.4}`);
  await sleep(1500);
  s = await snap();
  check('连播模式跳过空闲', s.t >= seg3.start_s - 0.05 && s.t < seg3.start_s + 2 && !s.paused, `下一分起点 ${seg3.start_s}，当前 ${s.t.toFixed(2)}`);

  // 只播这一分：播到结尾自动暂停
  await js(`document.querySelector('[data-mode=one]').click()`);
  await js(`document.getElementById('video').currentTime = ${seg3.end_s - 0.5}; document.getElementById('video').play()`);
  await sleep(1500);
  s = await snap();
  check('只播这一分：播完暂停', s.paused && Math.abs(s.t - seg3.end_s) < 0.3, `终点 ${seg3.end_s}，当前 ${s.t.toFixed(2)}，paused=${s.paused}`);

  // 原片模式：播放经过空闲时间不跳
  await js(`document.querySelector('[data-mode=all]').click()`);
  await js(`document.getElementById('video').currentTime = ${seg3.end_s + 0.2}; document.getElementById('video').play()`);
  await sleep(1200);
  s = await snap();
  check('原片模式：空闲时间正常播放', !s.paused && s.t > seg3.end_s + 0.5 && s.t < seg3.end_s + 3, `当前 ${s.t.toFixed(2)}，左上角“${s.badge}”`);
  await js(`document.querySelector('[data-mode=skip]').click()`);

  // ↓ 下一分
  const before = (await snap()).cur;
  await key('ArrowDown'); await sleep(800);
  s = await snap();
  check('↓ 跳到下一分', s.cur > before || before < 0, `列表高亮 ${before} → ${s.cur}，当前 ${s.t.toFixed(2)}`);

  // 切换视图不打断播放
  const t0 = (await snap()).t;
  await js(`[...document.querySelectorAll('#viewTabs button')].find(b => b.textContent.startsWith('热度图')).click()`);
  await sleep(800);
  s = await snap();
  check('切换视图不打断播放', !s.paused && s.t > t0, `${t0.toFixed(2)} → ${s.t.toFixed(2)}；面板：${s.title}`);
  check('URL 记住视图', s.url.includes('view=heatmap'), s.url);
  await shot('w1_02_heatmap_placeholder');
  await js(`[...document.querySelectorAll('#viewTabs button')].find(b => b.textContent.startsWith('片段')).click()`);

  // 主场选区图层
  await js(`document.getElementById('video').pause(); document.getElementById('video').currentTime = 300`);
  await sleep(600);
  await js(`[...document.querySelectorAll('#layerToggles label')].find(l => l.textContent.includes('主场选区')).querySelector('input').click()`);
  await sleep(800);
  const px = await js(`(() => { const c = document.getElementById('overlay'); const d = c.getContext('2d').getImageData(0,0,c.width,c.height).data; let n=0; for (let i=0;i<d.length;i+=4) if (d[i+3]>0) n++; return n; })()`);
  check('主场选区图层画出来了', px > 500, `非透明像素 ${px}`);
  await shot('w1_03_roi_layer');

  // [ ] 修改：只改不存（doubles01 是用户的标注）
  await js(`document.getElementById('video').pause(); document.getElementById('video').currentTime = ${seg3.start_s + 0.5}`); await sleep(500);
  await key('['); await sleep(300);
  s = await snap();
  check('[ 修改起点，标记未保存', s.side.includes('未保存') && s.status.includes('未保存'), s.side);
  await key(']'); await sleep(300);   // 起点等于当前时刻，再按 ] 应被拒绝
  const toast1 = await js(`document.getElementById('toast').textContent`);
  check('] 早于起点时拒绝修改并提示', toast1.startsWith('没改'), toast1);

  // 切换视频（有未保存修改时会弹确认框：自动接受）
  await send('Page.setInterceptFileChooserDialog', { enabled: false }).catch(() => {});
  ws.addEventListener('message', ev => { const m = JSON.parse(ev.data); if (m.method === 'Page.javascriptDialogOpening') send('Page.handleJavaScriptDialog', { accept: true }); });
  await js(`const sel = document.getElementById('videoSelect'); sel.value = 'doubles02'; sel.dispatchEvent(new Event('change'))`);
  await sleep(3000);
  s = await snap();
  check('切换到 doubles02', s.url.includes('doubles02') && s.dur > 100 && s.rallies >= 1, `时长 ${s.dur?.toFixed(1)}，${s.rallies} 条`);

  // 在 doubles02 上测保存（测完由外部脚本删除 labels/doubles02_segments.json）
  await js(`document.querySelectorAll('.rally')[0].click()`); await sleep(500);
  await js(`document.getElementById('video').pause(); document.getElementById('video').currentTime = 5`); await sleep(500);
  await key('['); await sleep(200); await key('s'); await sleep(800);
  s = await snap();
  check('S 保存到 labels/', s.status.includes('labels/doubles02_segments.json') && !s.side.includes('未保存'), s.status);
  await shot('w1_04_doubles02');
} catch (err) {
  console.log('ERROR', err.message);
  results.push({ name: '脚本异常', ok: false, detail: err.message });
} finally {
  const failed = results.filter(r => !r.ok).length;
  console.log(`\n${results.length - failed}/${results.length} 通过`);
  writeFileSync(`${outDir}/w1_results.json`, JSON.stringify(results, null, 2));
  ws?.close(); chrome.kill();
  process.exit(failed ? 1 : 0);
}
