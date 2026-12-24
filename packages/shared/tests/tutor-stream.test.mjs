import test from 'node:test';
import assert from 'node:assert/strict';
import { TutorStream } from '../src/utils/tutor-stream.ts';

test('one byte at a time, mixed delimiters and unknown events', () => {
  const raw = ': ping\r\ndata: {"content":"共 3 条，"}\r\n\r\n' +
    'data: {"internal":"ignore"}\n\ndata: {"choices":[{"delta":{"content":"已完成 2 条。"}}]}\n\n' +
    'data:[DONE]\r\n\r\ndata: {"text":"late"}\n\n';
  const stream = new TutorStream();
  const decoder = new TextDecoder();
  const output = [];
  for (const byte of new TextEncoder().encode(raw)) {
    stream.push(decoder.decode(Uint8Array.of(byte), {stream: true}), text => output.push(text));
  }
  assert.deepEqual(output, ['共 3 条，', '已完成 2 条。']);
  assert.equal(stream.finish(), output.join(''));
});

test('interrupted, malformed and error frames cannot complete a reply', () => {
  const stream = new TutorStream();
  stream.push('data: {"text":"partial"}\n\ndata: [DO', () => {});
  assert.throws(() => stream.finish(), /中断/);
  assert.throws(() => new TutorStream().push('data: {bad}\n', assert.fail), /格式异常/);
  assert.throws(() => new TutorStream().push('data: {"error":"拒绝"}\n', assert.fail), /拒绝/);
});
