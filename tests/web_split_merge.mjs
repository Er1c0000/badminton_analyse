// 验收：X 拆分、M 合并；“已核对到”之后的人工修改在重新加载后仍然保留。
// 用法：先 .\run.bat web --no-browser --port 8766，再 node tests/web_split_merge.mjs 8766
// 只在 doubles02 上写入。请用 bash tests/run_web_tests.sh 运行：它会备份用户文件、测完原样还原。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const URL_ = `http://localhost:${port}/?video=doubles02&view=segments`;
const t = await launch();
const rallies = () => t.js(`[...document.querySelectorAll('.rally')].map(e => e.querySelector('.meta').textContent)`);
const segsNow = () => t.js(`fetch('/api/doubles02/segments').then(r => r.json()).then(d => d.segments.filter(s => !s.deleted).map(s => [s.start_s, s.end_s, s.source]))`);
try {
  await t.goto(URL_, 3500);
  const before = await rallies();
  t.check('初始状态（第一段要长于 30 秒才能在 30 秒处拆）', before.length >= 1 && parseFloat(before[0].split('·')[1]) > 31, `${before.length} 分：${before.join(' | ')}`);

  await t.js(`document.querySelectorAll('.rally')[0].click()`); await sleep(400);
  await t.js(`const v = document.getElementById('video'); v.pause(); v.currentTime = 30`); await sleep(600);
  await t.key('x'); await sleep(300);
  let after = await rallies();
  t.check('X 在 30 秒拆成两分', after.length === before.length + 1 && after[0].includes('00:00') && after[1].startsWith('00:30'), after.slice(0, 3).join(' | '));

  await t.js(`document.querySelectorAll('.rally')[0].click()`); await sleep(300);
  await t.js(`document.getElementById('video').pause()`);
  await t.key('m'); await sleep(300);
  after = await rallies();
  t.check('M 合并回来', after.length === before.length && after[0] === before[0], after.slice(0, 2).join(' | '));

  await t.js(`document.getElementById('video').pause(); document.getElementById('video').currentTime = 10`); await sleep(500);
  await t.key('x'); await sleep(200);
  const tooClose = await t.js(`document.getElementById('toast').textContent`);
  // 10 秒在第 1 分中间，应该能拆；再在 10.1 秒拆应该被拒绝（离起点太近）
  await t.js(`document.getElementById('video').currentTime = 10.1`); await sleep(400);
  await t.key('x'); await sleep(200);
  const rejected = await t.js(`document.getElementById('toast').textContent`);
  t.check('离起止太近时拒绝拆分', rejected.startsWith('没拆'), `${tooClose} → ${rejected}`);

  // 保存后重新加载：“已核对到”是 0，修改都在它之后，必须保留
  await t.key('s'); await sleep(800);
  const saved = await rallies();
  await t.goto(URL_, 3500);
  const reloaded = await rallies();
  t.check('核对范围之后的修改重新加载后仍在', JSON.stringify(saved) === JSON.stringify(reloaded), `${saved.length} → ${reloaded.length} 分`);
  const api = await segsNow();
  t.check('人工段和自动段不重叠', api.every((a, i) => i === 0 || api[i - 1][1] <= a[0] + 1e-6), JSON.stringify(api));
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
