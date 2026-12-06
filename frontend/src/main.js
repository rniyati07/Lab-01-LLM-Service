import { requestChat, validateMessage } from './chat.js';

const byId = (id) => document.getElementById(id);
const transcript = byId('transcript');
const form = byId('composer');
const input = byId('message');
const send = byId('send');
const count = byId('count');
const formError = byId('composer-error');
const state = byId('state');
const announcement = byId('announcement');
const metrics = {
  provider: byId('provider'),
  model: byId('model'),
  cache: byId('cache'),
  ttft: byId('ttft'),
  latency: byId('latency'),
};

const waitingMessage = 'Waking up the server, please wait';
const numberFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
let running = false;
let endpoint;

try {
  const base = new URL(import.meta.env.VITE_API_BASE_URL?.trim());
  if (!['http:', 'https:'].includes(base.protocol) || base.username || base.password || base.search || base.hash) {
    throw new Error('Invalid API base URL');
  }
  endpoint = `${base.href.replace(/\/+$/, '')}/chat`;
  send.disabled = false;
} catch {
  formError.textContent = 'Set VITE_API_BASE_URL to the chat server URL and restart the frontend.';
  formError.hidden = false;
  setState('Unavailable', 'error');
}

function setState(label, status) {
  state.textContent = label;
  state.dataset.state = status;
  announcement.textContent = label === 'Waiting' ? waitingMessage : label;
}

function updateCount() {
  const { length, error } = validateMessage(input.value);
  count.textContent = `${numberFormat.format(length)} / 3,000`;
  count.classList.toggle('over-limit', Boolean(length && error));
}

function showInputError(message) {
  formError.textContent = message;
  formError.hidden = !message;
  input.setAttribute('aria-invalid', String(Boolean(message)));
}

function appendMessage(label, text, kind) {
  const message = document.createElement('article');
  message.className = `message ${kind}`;
  const heading = document.createElement('h3');
  heading.textContent = label;
  const content = document.createElement('p');
  content.className = 'message-text';
  content.textContent = text;
  message.append(heading, content);
  transcript.append(message);
  return { message, content };
}

function followTranscript(update) {
  const atBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 48;
  update();
  if (atBottom) transcript.scrollTop = transcript.scrollHeight;
}

input.addEventListener('input', () => {
  updateCount();
  if (endpoint && !formError.hidden) showInputError(validateMessage(input.value).error);
});

input.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!event.repeat && !running && endpoint) form.requestSubmit();
  }
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (running || !endpoint) return;

  const { message, error } = validateMessage(input.value);
  showInputError(error);
  if (error) {
    input.focus();
    return;
  }

  running = true;
  send.disabled = true;
  input.value = '';
  input.focus();
  updateCount();
  Object.values(metrics).forEach((metric) => { metric.textContent = '—'; });
  setState('Waiting', 'active');

  byId('empty').hidden = true;
  appendMessage('You', message, 'user');
  const reply = appendMessage('LLM Service', waitingMessage, 'assistant');
  reply.content.classList.add('waiting');
  transcript.scrollTop = transcript.scrollHeight;
  const answer = document.createTextNode('');

  try {
    await requestChat(endpoint, message, (name, data) => {
      if (name === 'meta') {
        metrics.provider.textContent = data.provider;
        metrics.model.textContent = data.model;
        metrics.cache.textContent = data.cache_hit ? 'Yes' : 'No';
      }
      if (name === 'token' && data.text) {
        followTranscript(() => {
          if (!answer.parentNode) {
            reply.content.replaceChildren(answer);
            reply.content.classList.remove('waiting');
            setState('Streaming', 'active');
          }
          answer.appendData(data.text);
        });
      }
      if (name === 'done') {
        metrics.ttft.textContent = `${numberFormat.format(data.ttft_ms)} ms`;
        metrics.latency.textContent = `${numberFormat.format(data.latency_ms)} ms`;
      }
    });
    if (!answer.parentNode) throw new Error('The server returned an empty response. Please try again.');
    setState('Complete', 'complete');
  } catch (error) {
    followTranscript(() => {
      if (!answer.parentNode) reply.content.remove();
      const notice = document.createElement('p');
      notice.className = 'stream-error';
      notice.setAttribute('role', 'alert');
      notice.textContent = error.message;
      reply.message.append(notice);
    });
    if (!input.value && !answer.parentNode) {
      input.value = message;
      updateCount();
    }
    setState('Request failed', 'error');
  } finally {
    running = false;
    send.disabled = false;
  }
});
