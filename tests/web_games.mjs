// 验收：片段视图里的“近端身份”——显示第几局；对调 A、B、从这一分开新局，再点一次撤销。用 doubles03。
// 会写 labels/doubles03_games.json，run_web_tests.sh 负责测前备份、测后还原。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const t = await launch();
const api = p => fetch(`http://localhost:${port}${p}`).then(r => r.json());
try {
  const before = await api('/api/doubles03/near_tracks');
  t.check('近端身份数据里有分局', before.games?.length >= 2, `${before.games?.length} 局，${before.rallies?.length} 分`);

  await t.goto(`http://localhost:${port}/?video=doubles03&view=segments`, 3500);
  // 选第 20 分（列表里第 20 个没删除的）
  await t.js(`[...document.querySelectorAll('.rally')].filter(e => !e.classList.contains('deleted'))[19].click()`); await sleep(1500);
  await t.js(`document.getElementById('video').pause()`);
  const info = await t.js(`document.getElementById('panelBody').textContent`);
  t.check('片段视图显示这一分在第几局', /第 \d+ 局 \/ 共 \d+ 局 · 这一局的第 \d+\/\d+ 分/.test(info), (info.match(/第 \d+ 局[^分]*分/) || [''])[0]);
  const seg = await t.js(`(async () => { const r = await fetch('/api/doubles03/segments').then(r => r.json()); const s = r.segments.filter(s => !s.deleted)[19]; return [s.start_s, s.end_s]; })()`);
  const rallyOf = d => d.rallies.find(r => r.start_s - 0.05 <= (seg[0] + seg[1]) / 2 && (seg[0] + seg[1]) / 2 <= r.end_s);
  const r0 = rallyOf(before);

  const click = async name => { await t.js(`[...document.querySelectorAll('[data-near]')].find(b => b.dataset.near === '${name}').click()`); await sleep(5000); };
  await click('swap');
  const r1 = rallyOf(await api('/api/doubles03/near_tracks'));
  t.check('对调 A、B：这一分的 A 变成原来的 B', JSON.stringify(r1.A[0]) === JSON.stringify(r0.B[0]) && r1.swapped === true, `A 第一个点 ${JSON.stringify(r1.A[0]?.slice(0, 3))}`);
  const mark = await t.js(`document.getElementById('panelBody').textContent`);
  t.check('面板标出“A、B 已人工对调”', mark.includes('A、B 已人工对调'), '');
  await t.shot('games_swap');
  await click('swap');
  const r2 = rallyOf(await api('/api/doubles03/near_tracks'));
  t.check('再点一次撤销对调', JSON.stringify(r2.A[0]) === JSON.stringify(r0.A[0]) && !r2.swapped, '');

  await click('split');
  const after = await api('/api/doubles03/near_tracks');
  t.check('从这一分开新局：局数 +1', after.games.length === before.games.length + 1, `${before.games.length} → ${after.games.length} 局`);
  const joinOk = await t.js(`!document.querySelector('[data-near=join]').disabled`);
  t.check('新局的第一分可以“并入上一局”', joinOk, '');
  await click('split');
  const undo = await api('/api/doubles03/near_tracks');
  t.check('再点一次撤销拆分', undo.games.length === before.games.length, `${undo.games.length} 局`);
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
