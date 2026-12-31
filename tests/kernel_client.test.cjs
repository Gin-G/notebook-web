// Runs app/static/js/kernel.js against a fake socket.
const assert = require('node:assert');
const path = require('node:path');

global.window = {};
global.WebSocket = { OPEN: 1 };
require(path.join(__dirname, '../app/static/js/kernel.js'));

function client() {
  const kernel = new window.KernelClient();
  const sent = [];
  kernel._ws = { readyState: 1, send: (text) => sent.push(JSON.parse(text)) };
  return { kernel, sent };
}
const status = (state) => ({ header: { msg_type: 'status' }, content: { execution_state: state } });

for (const state of ['restarting', 'dead']) {
  const { kernel, sent } = client();
  const events = [];
  kernel.runCell(3, { error: (m) => events.push(m.content.ename), onDone: (m) => events.push(m) });
  assert.deepEqual(Object.keys(sent[0]).sort(), ['id', 'run']);
  kernel._onMessage(status('busy'));
  assert.deepEqual(events, []);
  kernel._onMessage(status(state));
  kernel._onMessage(status(state));
  assert.deepEqual(events, ['The kernel crashed', null]);
}

// Output that arrives after the reply still counts; done means idle too.
{
  const { kernel, sent } = client();
  const events = [];
  kernel.runCell(1, { stream: (m) => events.push(m.content.text), onDone: (m) => events.push(m.content.status) });
  const from = (msg_type, content) => ({ header: { msg_type }, parent_header: { msg_id: sent[0].id }, content });
  kernel._onMessage(from('execute_reply', { status: 'ok' }));
  kernel._onMessage(from('stream', { text: 'late' }));
  kernel._onMessage(from('status', { execution_state: 'idle' }));
  assert.deepEqual(events, ['late', 'ok']);
}
