import assert from 'node:assert/strict';
import test from 'node:test';

const { readChatStream, validateMessage, requestChat } = await import('../src/chat.js');

const meta = { provider: 'groq', model: 'openai/gpt-oss-20b', cache_hit: true };
const done = { status: 'success', ttft_ms: 0.5, latency_ms: 1.84, chunks: 1, finish_reason: 'stop' };

function event(name, data, newline = '\n') {
  return `event: ${name}${newline}data: ${JSON.stringify(data)}${newline}${newline}`;
}

function stream(text) {
  const bytes = new TextEncoder().encode(text);
  return new ReadableStream({
    pull(controller) {
      const offset = this.offset ?? 0;
      if (offset === bytes.length) {
        controller.close();
      } else {
        controller.enqueue(bytes.subarray(offset, offset + 1));
        this.offset = offset + 1;
      }
    },
  });
}

for (const newline of ['\n', '\r\n']) {
  test(`reads fragmented ${JSON.stringify(newline)} events and preserves Unicode and cache metadata`, async () => {
    const events = [];
    const token = { text: 'नमस्ते 🌏\n<b>literal text</b>' };
    const body = stream(event('meta', meta, newline) + event('token', token, newline) + event('done', done, newline));
    await readChatStream(body, (name, data) => events.push([name, data]));
    assert.deepEqual(events, [['meta', meta], ['token', token], ['done', done]]);
  });
}

test('delivers text before completion arrives', async () => {
  let controller;
  const body = new ReadableStream({ start(source) { controller = source; } });
  const encoder = new TextEncoder();
  const received = [];
  let signalToken;
  const tokenReceived = new Promise((resolve) => { signalToken = resolve; });
  const reading = readChatStream(body, (name, data) => {
    received.push(name);
    if (name === 'token') signalToken(data.text);
  });
  controller.enqueue(encoder.encode(event('meta', { ...meta, cache_hit: false }) + event('token', { text: 'First' })));
  assert.equal(await tokenReceived, 'First');
  assert.deepEqual(received, ['meta', 'token']);
  controller.enqueue(encoder.encode(event('done', done)));
  await reading;
});

test('surfaces the SSE error and preserves already delivered text', async () => {
  const received = [];
  const error = { status: 'failed', code: 'stream_interrupted', message: 'The response was interrupted. Please try again.' };
  const body = stream(event('token', { text: 'Partial' }) + event('error', error));
  await assert.rejects(readChatStream(body, (name, data) => received.push([name, data])), /The response was interrupted/);
  assert.deepEqual(received, [['token', { text: 'Partial' }]]);
});

test('rejects an interrupted stream or an invalid completion', async () => {
  await assert.rejects(readChatStream(stream(event('token', { text: 'Partial' })), () => {}), /ended before completion/);
  await assert.rejects(readChatStream(stream(event('done', done).slice(0, -1)), () => {}), /ended before completion/);
  await assert.rejects(readChatStream(stream(event('done', { ...done, latency_ms: null })), () => {}), /invalid event/);
});

test('distinguishes transport failures from a successful end of stream', async () => {
  const body = new ReadableStream({ start(controller) { controller.error(new TypeError('Lost connection')); } });
  await assert.rejects(readChatStream(body, () => {}), /connection was lost/);
});

test('accepts messages up to the trimmed 3000 Unicode character limit', () => {
  const message = '🌏'.repeat(3000);
  assert.deepEqual(validateMessage(`  ${message}  `), { message, length: 3000, error: '' });
  assert.match(validateMessage(`${message}a`).error, /3,000/);
  assert.match(validateMessage(' \n ').error, /Enter a message/);
  assert.equal(validateMessage(`\u0085${message}\u0085`).length, 3000);
  assert.deepEqual(validateMessage('\uFEFF'), { message: '\uFEFF', length: 1, error: '' });
});

test('sends only the current message and handles HTTP errors', async () => {
  const fakeFetch = async (url, options) => {
    assert.equal(url, 'https://api.example/chat');
    assert.equal(options.method, 'POST');
    assert.equal(options.credentials, 'omit');
    assert.equal(options.headers['Content-Type'], 'application/json');
    assert.deepEqual(JSON.parse(options.body), { message: 'Hello' });
    return Response.json({ detail: 'All LLM providers are currently unavailable.' }, { status: 503 });
  };
  await assert.rejects(requestChat('https://api.example/chat', 'Hello', () => {}, fakeFetch), /HTTP 503.*providers/);
});

test('offers recovery for network failures and unexpected content types', async () => {
  const failedFetch = async () => { throw new TypeError('Failed to fetch'); };
  await assert.rejects(requestChat('https://api.example/chat', 'Hello', () => {}, failedFetch), /Could not connect/);
  await assert.rejects(requestChat('https://api.example/chat', 'Hello', () => {}, async () => new Response('OK')), /did not return a chat stream/);
});
