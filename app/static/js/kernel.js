/**
 * kernel.js — Jupyter kernel WebSocket client.
 *
 * Asks for cells by number and dispatches the Jupyter messages that come back.
 * Connects to the FastAPI WebSocket proxy at /ws/kernel/{sessionId}.
 *
 * Exposed as window.KernelClient.
 */
window.KernelClient = (function () {
  'use strict';

  function uuid4() {
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
      const r = (Math.random() * 16) | 0;
      return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
    });
  }

  class KernelClient {
    constructor() {
      this._ws            = null;
      this._sessionId     = null;   // our app session ID (used in WS URL)
      this._pending       = new Map(); // msg_id → {callbacks}
      this.kernelStatus   = 'unknown';
      this.onStatusChange = null;  // (status: string) => void
      this.onDisconnect   = null;  // (event) => void
    }

    // ── Connection ────────────────────────────────────────────────────

    connect(appSessionId) {
      this._sessionId = appSessionId;
      return new Promise((resolve, reject) => {
        const proto  = location.protocol === 'https:' ? 'wss:' : 'ws:';
        const url    = `${proto}//${location.host}/ws/kernel/${appSessionId}`;
        this._ws     = new WebSocket(url);

        const onOpen = () => {
          this._ws.removeEventListener('error', onError);
          this._ws.addEventListener('message', e => this._onMessage(JSON.parse(e.data)));
          this._ws.addEventListener('close',   e => this._onClose(e));
          resolve();
        };
        const onError = (e) => {
          this._ws.removeEventListener('open', onOpen);
          reject(new Error('WebSocket connection failed'));
        };

        this._ws.addEventListener('open',  onOpen, { once: true });
        this._ws.addEventListener('error', onError, { once: true });
      });
    }

    disconnect() {
      if (this._ws) {
        this._ws.close(1000, 'client disconnect');
        this._ws = null;
      }
    }

    get connected() {
      return this._ws !== null && this._ws.readyState === WebSocket.OPEN;
    }

    // ── Run a cell ────────────────────────────────────────────────────
    //
    // Only the cell's number is sent. The server has the code.

    runCell(cell, callbacks = {}) {
      if (!this.connected) throw new Error('Kernel not connected');
      const id = uuid4();
      this._pending.set(id, { callbacks });
      this._ws.send(JSON.stringify({ run: cell, id }));
    }

    // ── Use a control ─────────────────────────────────────────────────
    //
    // change is { value } or { click: true }. The server checks it.

    sendWidget(widget, change, callbacks = {}) {
      if (!this.connected) throw new Error('Kernel not connected');
      const id = uuid4();
      this._pending.set(id, { callbacks, replied: true });  // these get no reply
      this._ws.send(JSON.stringify({ widget, id, ...change }));
    }

    // ── Message dispatch ──────────────────────────────────────────────

    _onMessage(msg) {
      const msgType  = msg.header?.msg_type;
      const parentId = msg.parent_header?.msg_id;

      // ── Global: kernel status ──
      if (msgType === 'status') {
        this.kernelStatus = msg.content?.execution_state ?? 'unknown';
        if (this.onStatusChange) this.onStatusChange(this.kernelStatus);
        // Jupyter replaces a crashed kernel by itself, and never answers the
        // cells it was running.
        if (['restarting', 'autorestarting', 'dead'].includes(this.kernelStatus)) {
          this._abandonPending({
            ename: 'The kernel crashed',
            evalue: 'It may have run out of memory. Everything it had loaded is gone, so run the notebook again from the top.',
            traceback: [],
          });
          window.Widgets?.detach();
          return;
        }
      }

      if (msgType?.startsWith('comm_')) { window.Widgets?.onComm(msg); return; }

      const request = this._pending.get(parentId);
      if (!request) return;

      // Done when the kernel has replied and is idle again. The reply travels
      // separately and can arrive before the last of the output.
      if (msgType === 'execute_reply') {
        request.replied = true;
        request.reply = msg;
      } else if (msgType === 'status') {
        request.idle = this.kernelStatus === 'idle';
      } else if (!window.Widgets?.intercept(msg)) {
        request.callbacks[msgType]?.(msg);
      }
      if (request.replied && request.idle) {
        this._pending.delete(parentId);
        request.callbacks.onDone?.(request.reply ?? null);
      }
    }

    // No more replies are coming: finish the cells that were waiting.
    _abandonPending(error) {
      const waiting = [...this._pending.values()];
      this._pending.clear();
      for (const { callbacks } of waiting) {
        if (error) callbacks.error?.({ header: { msg_type: 'error' }, content: error });
        callbacks.onDone?.(null);
      }
    }

    _onClose(event) {
      this._ws = null;
      this._abandonPending();
      window.Widgets?.detach();
      this.kernelStatus = 'error';
      if (this.onStatusChange) this.onStatusChange('error');
      if (this.onDisconnect) this.onDisconnect(event);
    }
  }

  return KernelClient;
})();
