const MAX_MESSAGE_LENGTH = 3000;

export function validateMessage(input) {
  // Match Pydantic's Unicode whitespace rules before counting code points.
  const message = input.replace(/^\p{White_Space}+|\p{White_Space}+$/gu, '');
  const length = [...message].length;
  let error = '';
  if (!length) error = 'Enter a message.';
  if (length > MAX_MESSAGE_LENGTH) error = 'Keep your message to 3,000 characters or fewer.';
  return { message, length, error };
}

function parseEvent(block) {
  let name;
  const dataLines = [];
  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith('event:')) name = line.slice(6).trim();
    if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
  }
  if (!['meta', 'token', 'done', 'error'].includes(name)) return null;

  const invalidEvent = 'The server sent an invalid event. Please try again.';
  let data;
  try {
    data = JSON.parse(dataLines.join('\n'));
  } catch {
    throw new Error(invalidEvent);
  }
  if (!data || typeof data !== 'object') throw new Error(invalidEvent);
  if (name === 'error') {
    throw new Error(typeof data.message === 'string' && data.message.trim()
      ? data.message
      : 'The server could not complete the response. Please try again.');
  }
  if (name === 'meta' && (typeof data.provider !== 'string' || !data.provider
    || typeof data.model !== 'string' || !data.model || typeof data.cache_hit !== 'boolean')) {
    throw new Error(invalidEvent);
  }
  if (name === 'token' && typeof data.text !== 'string') throw new Error(invalidEvent);
  if (name === 'done' && (data.status !== 'success'
    || !Number.isFinite(data.ttft_ms) || data.ttft_ms < 0
    || !Number.isFinite(data.latency_ms) || data.latency_ms < 0
    || !Number.isInteger(data.chunks) || data.chunks < 1
    || typeof data.finish_reason !== 'string' || !data.finish_reason)) {
    throw new Error(invalidEvent);
  }
  return { name, data };
}

export async function readChatStream(body, onEvent) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const separator = /(?:\r?\n){2}/;
  let buffer = '';
  let ended = false;

  try {
    while (!ended) {
      const chunk = await reader.read().catch(() => {
        throw new Error('The server connection was lost. Please try again.');
      });
      ended = chunk.done;
      buffer += decoder.decode(chunk.value, { stream: !ended });

      let boundary;
      while ((boundary = separator.exec(buffer))) {
        const event = parseEvent(buffer.slice(0, boundary.index));
        buffer = buffer.slice(boundary.index + boundary[0].length);
        if (event) {
          onEvent(event.name, event.data);
          if (event.name === 'done') return;
        }
      }
    }
    throw new Error('The response ended before completion. Please try again.');
  } finally {
    if (!ended) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export async function requestChat(url, message, onEvent, fetchResponse = fetch) {
  let response;
  try {
    response = await fetchResponse(url, {
      method: 'POST',
      credentials: 'omit',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({ message }),
    });
  } catch {
    throw new Error('Could not connect to the chat server. Check your connection and try again.');
  }

  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = typeof payload?.detail === 'string' ? payload.detail : 'Please try again.';
    throw new Error(`Request failed (HTTP ${response.status}). ${detail}`);
  }

  const contentType = response.headers.get('content-type')?.split(';')[0].trim().toLowerCase();
  if (contentType !== 'text/event-stream' || !response.body) {
    throw new Error('The server did not return a chat stream. Please try again.');
  }
  await readChatStream(response.body, onEvent);
}
