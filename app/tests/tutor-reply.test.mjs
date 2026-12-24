import assert from 'node:assert/strict';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const vite = await createServer({
  root: fileURLToPath(new URL('../', import.meta.url)),
  esbuild: { jsx: 'automatic' },
  configFile: false,
  server: { middlewareMode: true, hmr: false },
  optimizeDeps: { noDiscovery: true },
});
after(() => vite.close());
const { TutorReply } = await vite.ssrLoadModule('@zhiqu/shared/tutor-reply');
const render = (text, streaming = false) =>
  renderToStaticMarkup(createElement(TutorReply, { text, streaming }));

test('keep waiting until the first non-whitespace reply and stop on completion', () => {
  assert.match(render('  \n', true), /role="status".*思考中/);
  assert.doesNotMatch(render('李白', true), /思考中/);
  assert.match(render('李白', true), /aria-busy="true"/);
  assert.match(render('李白'), /aria-busy="false"/);
});

test('streamed and saved replies render Chinese emphasis, lists, poems, tables and code', () => {
  const text = [
    '李白被后人称为**“诗仙”**。', '', '## 一、李白的基本资料', '',
    '- **姓名：**李白', '- 代表作：《静夜思》', '',
    '> 飞流直下三千尺，', '> 疑是银河落九天。', '',
    '| 诗歌特点 | 经典诗句 |', '| --- | --- |', '| 想象丰富 | 疑是银河落九天 |',
    '', '```js', 'const s = "**literal**";', '```',
  ].join('\n');
  const html = render(text);
  assert.equal(render(text, true).replace('aria-busy="true"', 'aria-busy="false"'), html);
  assert.match(html, /<strong>“诗仙”<\/strong>/);
  assert.match(html, /<h2>一、李白的基本资料<\/h2>/);
  assert.match(html, /<li><strong>姓名：<\/strong>李白<\/li>/);
  assert.match(html, /<blockquote>[\s\S]*三千尺，<br\s*\/>/);
  assert.match(html, /<table>[\s\S]*<td>想象丰富<\/td>/);
  assert.match(html, /<pre><code[^>]*>[^<]*\*\*literal\*\*/);
});

test('do not execute model HTML or fetch external images', () => {
  const html = render('<img src=x onerror=alert(1)>\n\n[链接](javascript:alert(1)) ![图](https://example.invalid/p.png)');
  assert.doesNotMatch(html, /<img|javascript:|onerror=|example.invalid/);
});
