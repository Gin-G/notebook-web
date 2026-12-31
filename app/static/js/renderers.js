/**
 * renderers.js — MIME output renderers and ANSI-to-HTML converter.
 * Exposed on window.Renderers.
 */
window.Renderers = (function () {
  'use strict';

  // ── Helpers ────────────────────────────────────────────────────────────

  function escHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function normaliseText(val) {
    return Array.isArray(val) ? val.join('') : String(val ?? '');
  }

  // ── ANSI parser ────────────────────────────────────────────────────────
  //  Converts ANSI escape sequences to <span class="ansi-*"> HTML.

  const FG_NORMAL = ['black','red','green','yellow','blue','magenta','cyan','white'];
  const FG_BRIGHT = ['bright-black','bright-red','bright-green','bright-yellow',
                     'bright-blue','bright-magenta','bright-cyan','bright-white'];
  const BG_NORMAL = ['bg-black','bg-red','bg-green','bg-yellow',
                     'bg-blue','bg-magenta','bg-cyan','bg-white'];

  function ansiToHtml(raw) {
    const ESC = /\x1b\[([0-9;]*)m/g;
    const parts = [];
    let lastIdx = 0;
    let openSpans = 0;
    let match;

    while ((match = ESC.exec(raw)) !== null) {
      // Push literal text before the escape
      if (match.index > lastIdx) {
        parts.push(escHtml(raw.slice(lastIdx, match.index)));
      }
      lastIdx = match.index + match[0].length;

      const codes = match[1] ? match[1].split(';').map(Number) : [0];

      for (const code of codes) {
        if (code === 0) {
          // Reset — close all open spans
          for (let i = 0; i < openSpans; i++) parts.push('</span>');
          openSpans = 0;
        } else if (code === 1) {
          parts.push('<span class="ansi-bold">'); openSpans++;
        } else if (code === 3) {
          parts.push('<span class="ansi-italic">'); openSpans++;
        } else if (code === 4) {
          parts.push('<span class="ansi-underline">'); openSpans++;
        } else if (code >= 30 && code <= 37) {
          parts.push(`<span class="ansi-fg-${FG_NORMAL[code - 30]}">`); openSpans++;
        } else if (code >= 90 && code <= 97) {
          parts.push(`<span class="ansi-fg-${FG_BRIGHT[code - 90]}">`); openSpans++;
        } else if (code >= 40 && code <= 47) {
          parts.push(`<span class="ansi-${BG_NORMAL[code - 40]}">`); openSpans++;
        }
        // Unknown codes: ignore
      }
    }

    // Remaining text after last escape
    if (lastIdx < raw.length) {
      parts.push(escHtml(raw.slice(lastIdx)));
    }
    // Close any still-open spans
    for (let i = 0; i < openSpans; i++) parts.push('</span>');

    return parts.join('');
  }

  // ── MIME renderers ─────────────────────────────────────────────────────

  const MIME_PRIORITY = [
    'text/html',
    'image/svg+xml',
    'image/png',
    'image/jpeg',
    'image/gif',
    'application/json',
    'text/plain',
  ];

  // Images in the notebook's own repo, which its pages name by relative path.
  const IMAGE = /\.(png|jpe?g|gif|svg|webp)$/i;

  function repoUrl(address) {
    const base = window.NB_CONFIG?.filesUrl;
    if (!base || !address || /^([a-z][a-z0-9+.-]*:|\/|#)/i.test(address)) return null;
    const url = new URL(address, new URL(base, location.origin));
    return IMAGE.test(url.pathname) ? url.pathname : null;
  }

  /** Like innerHTML, but with addresses of the repo's images made to work. */
  function setHtml(el, html) {
    const template = document.createElement('template');  // loads nothing yet
    template.innerHTML = html;
    for (const [selector, attribute] of [['img[src]', 'src'], ['a[href]', 'href']]) {
      for (const found of template.content.querySelectorAll(selector)) {
        const url = repoUrl(found.getAttribute(attribute));
        if (url) found.setAttribute(attribute, url);
      }
    }
    el.replaceChildren(template.content);
  }

  // MathJax downloads in the background. Until it's ready, window.MathJax is
  // only its settings, so wait rather than calling it.
  let mathReady = null;

  function typesetMath(el) {
    mathReady ??= new Promise((resolve) => {
      if (window.MathJax?.typesetPromise) resolve();
      else document.getElementById('mathjax-script')?.addEventListener('load', resolve);
    });
    mathReady.then(() => MathJax.typesetPromise([el])).catch(() => {});
  }

  function renderMimeBundle(data) {
    const view = window.Widgets && data[Widgets.VIEW];
    // Saved output names controls that no longer exist; show its text instead.
    if (view && Widgets.has(view.model_id)) {
      const el = document.createElement('div');
      el.className = 'output-item output-widget';
      el.appendChild(Widgets.render(view.model_id));
      return el;
    }
    for (const mime of MIME_PRIORITY) {
      if (data[mime] !== undefined && data[mime] !== null) {
        return renderMime(mime, data[mime]);
      }
    }
    return null;
  }

  function renderMime(mime, value) {
    const el = document.createElement('div');
    el.className = 'output-item';

    if (mime === 'text/html') {
      const inner = document.createElement('div');
      inner.className = 'output-html';
      setHtml(inner, normaliseText(value));
      el.appendChild(inner);

    } else if (mime === 'image/svg+xml') {
      const inner = document.createElement('div');
      inner.className = 'output-image';
      inner.innerHTML = normaliseText(value);
      el.appendChild(inner);

    } else if (mime === 'image/png') {
      const img = document.createElement('img');
      img.className = 'output-image';
      img.src = `data:image/png;base64,${normaliseText(value).replace(/\n/g, '')}`;
      img.alt = 'output image';
      const wrap = document.createElement('div');
      wrap.className = 'output-image';
      wrap.appendChild(img);
      el.appendChild(wrap);

    } else if (mime === 'image/jpeg') {
      const img = document.createElement('img');
      img.src = `data:image/jpeg;base64,${normaliseText(value).replace(/\n/g, '')}`;
      img.alt = 'output image';
      const wrap = document.createElement('div');
      wrap.className = 'output-image';
      wrap.appendChild(img);
      el.appendChild(wrap);

    } else if (mime === 'image/gif') {
      const img = document.createElement('img');
      img.src = `data:image/gif;base64,${normaliseText(value).replace(/\n/g, '')}`;
      img.alt = 'output image';
      const wrap = document.createElement('div');
      wrap.className = 'output-image';
      wrap.appendChild(img);
      el.appendChild(wrap);

    } else if (mime === 'application/json') {
      const pre = document.createElement('pre');
      pre.className = 'output-text';
      pre.textContent = JSON.stringify(value, null, 2);
      el.appendChild(pre);

    } else {
      // text/plain fallback
      const pre = document.createElement('pre');
      pre.className = 'output-text';
      pre.innerHTML = ansiToHtml(normaliseText(value));
      el.appendChild(pre);
    }

    return el;
  }

  // ── Output-type dispatchers ────────────────────────────────────────────

  function renderOutput(output) {
    switch (output.output_type) {
      case 'stream':       return renderStream(output);
      case 'display_data': return renderDisplayData(output);
      case 'execute_result': return renderExecuteResult(output);
      case 'error':        return renderError(output);
      default:             return null;
    }
  }

  function renderStream(output) {
    const text = normaliseText(output.text);
    const pre  = document.createElement('pre');
    pre.className = output.name === 'stderr' ? 'output-stderr' : 'output-stdout';
    pre.innerHTML = ansiToHtml(text);
    const wrap = document.createElement('div');
    wrap.className = 'output-item';
    wrap.appendChild(pre);
    return wrap;
  }

  function renderDisplayData(output) {
    return renderMimeBundle(output.data || {});
  }

  function renderExecuteResult(output) {
    return renderMimeBundle(output.data || {});
  }

  function renderError(output) {
    const traceback = (output.traceback || [])
      .map(line => ansiToHtml(line))
      .join('\n');

    const wrap  = document.createElement('div');
    wrap.className = 'output-error output-item';

    const name  = document.createElement('div');
    name.className = 'error-name';
    name.textContent = `${output.ename}: ${output.evalue}`;

    const tb = document.createElement('pre');
    tb.className = 'error-traceback';
    tb.innerHTML = traceback;

    wrap.appendChild(name);
    wrap.appendChild(tb);
    return wrap;
  }

  // ── Output areas ───────────────────────────────────────────────────────

  /** Where output messages appear, one after another: a cell, or an Output widget. */
  class OutputArea {
    static TYPES = ['stream', 'display_data', 'execute_result', 'error', 'clear_output'];
    static #areas = new WeakMap();

    constructor(el) {
      this.el = el;
      this.clearFirst = false;
      OutputArea.#areas.set(el, this);
    }

    /** The cell's area that an element is in. */
    static around(el) {
      return OutputArea.#areas.get(el?.closest('.cell-output'));
    }

    add(msg) {
      const type = msg.header.msg_type;
      if (type !== 'clear_output') this.addOutput({ output_type: type, ...msg.content });
      else if (msg.content.wait) this.clearFirst = true;  // no flicker: when the next one comes
      else this.el.replaceChildren();
    }

    addOutput(output) {
      if (this.clearFirst) this.el.replaceChildren();
      this.clearFirst = false;
      const el = renderOutput(output);
      if (!el) return;
      if (output.output_type === 'stream') {
        // One <pre> for consecutive text, rather than one per message.
        const cls = output.name === 'stderr' ? 'output-stderr' : 'output-stdout';
        const last = this.el.lastElementChild?.querySelector(`:scope > .${cls}`);
        if (last) { last.innerHTML += el.querySelector(`.${cls}`).innerHTML; return; }
      }
      this.el.appendChild(el);
      if (['display_data', 'execute_result'].includes(output.output_type)) typesetMath(el);
    }
  }

  // ── Public API ─────────────────────────────────────────────────────────

  return {
    renderOutput,
    renderStream,
    renderDisplayData,
    renderExecuteResult,
    renderError,
    renderMimeBundle,
    ansiToHtml,
    escHtml,
    setHtml,
    typesetMath,
    OutputArea,
  };
})();
