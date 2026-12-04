// 无界面 Chrome 的最小驱动（Chrome DevTools Protocol，用 Node 自带的 WebSocket，不用装包）。
import { spawn } from 'node:child_process';
import { writeFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
export const sleep = ms => new Promise(r => setTimeout(r, ms));

export async function launch({ outDir = 'working/test', port = 9333, width = 1600, height = 900 } = {}) {
  mkdirSync(outDir, { recursive: true });
  const proc = spawn(CHROME, [
    '--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${resolve(outDir, 'chrome-profile')}`,
    '--autoplay-policy=no-user-gesture-required', `--window-size=${width},${height}`, '--mute-audio', '--enable-logging=stderr', 'about:blank',
  ], { stdio: ['ignore', 'ignore', 'pipe'] });
  let ws, chromeLog = '';
  proc.stderr.setEncoding('utf8');
  proc.stderr.on('data', chunk => { chromeLog = (chromeLog + chunk).slice(-3000); });
  for (let i = 0; i < 80 && !ws; i++) {
    try {
      const page = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === 'page');
      if (page) ws = new WebSocket(page.webSocketDebuggerUrl);
    } catch {}
    if (proc.exitCode !== null) break;
    if (!ws) await sleep(500);
  }
  if (!ws) {
    proc.kill();
    throw new Error(`Chrome 没有启动（退出码 ${proc.exitCode ?? '未知'}）\n${chromeLog.trim()}`);
  }
  await new Promise(r => ws.addEventListener('open', r, { once: true }));
  let id = 0; const pending = new Map();
  ws.addEventListener('message', ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
    if (m.method === 'Runtime.exceptionThrown') console.log('  [页面异常]', m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
    if (m.method === 'Page.javascriptDialogOpening') send('Page.handleJavaScriptDialog', { accept: true });
  });
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  await send('Runtime.enable'); await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });

  const results = [];
  const api = {
    send,
    async js(expr) {
      const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
      if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || 'eval error');
      return r.result.result.value;
    },
    async goto(url, wait = 3000) { await send('Page.navigate', { url }); await sleep(wait); },
    async key(k) { await send('Input.dispatchKeyEvent', { type: 'keyDown', key: k }); await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k }); },
    async mouse(type, x, y, { button = 'left', clickCount = 1 } = {}) {
      await send('Input.dispatchMouseEvent', { type, x, y, button, clickCount, buttons: type === 'mouseMoved' && button === 'left' ? 1 : 0 });
    },
    async drag(x1, y1, x2, y2, steps = 8) {
      await api.mouse('mouseMoved', x1, y1, { button: 'none' });
      await api.mouse('mousePressed', x1, y1);
      for (let i = 1; i <= steps; i++) await api.mouse('mouseMoved', x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps);
      await api.mouse('mouseReleased', x2, y2);
    },
    async shot(name) {
      const r = await send('Page.captureScreenshot', { format: 'png' });
      writeFileSync(`${outDir}/${name}.png`, Buffer.from(r.result.data, 'base64'));
    },
    check(name, ok, detail = '') { results.push({ name, ok, detail }); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  — ' + detail : ''}`); },
    finish() {
      const failed = results.filter(r => !r.ok).length;
      console.log(`\n${results.length - failed}/${results.length} 通过`);
      ws.close(); proc.kill();
      return failed;
    },
  };
  return api;
}
