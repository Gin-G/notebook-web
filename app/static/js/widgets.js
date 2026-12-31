/**
 * widgets.js — ipywidgets controls: sliders, dropdowns, checkboxes, buttons…
 *
 * The kernel describes each control and the page draws it. Moving one sends
 * only its new value and its id; the server checks both (kernel_proxy.py).
 * Controls for typing text are shown but can't be used: see README.md.
 *
 * Exposed as window.Widgets.
 */
window.Widgets = (function () {
  'use strict';

  const VIEW = 'application/vnd.jupyter.widget-view+json';
  const REF  = 'IPY_MODEL_';

  const models = new Map();  // comm id → { id, name, state, views, outputs, inflight, queued }
  let captures = [];         // Output widgets collecting output: [{ model, msgId }], newest last
  let kernel   = null;

  // ── Messages from the kernel ───────────────────────────────────────────

  function onComm(msg) {
    const { comm_id: id, target_name: target, data } = msg.content;
    if (msg.header.msg_type === 'comm_open') {
      if (target !== 'jupyter.widget') return;
      const state = data?.state ?? {};
      const model = { id, name: (state._model_name ?? '').replace(/Model$/, ''), state,
                      views: [], outputs: [...(state.outputs ?? [])] };
      models.set(id, model);
      capture(model, state.msg_id);
      return;
    }
    const model = models.get(id);
    if (!model) return;
    if (msg.header.msg_type === 'comm_close') {
      models.delete(id);
      captures = captures.filter(c => c.model !== model);
    } else if (data?.method === 'update') {
      change(model, data.state ?? {});
    }
  }

  function change(model, changes) {
    Object.assign(model.state, changes);
    if ('msg_id' in changes) capture(model, changes.msg_id);
    if ('outputs' in changes) model.outputs = [...changes.outputs];
    for (const update of model.views) update(changes);
    for (const key of Object.keys(changes)) followLinks(model, key);
  }

  function capture(model, msgId) {
    captures = captures.filter(c => c.model !== model);
    if (msgId) captures.push({ model, msgId });
  }

  /** Give a message to the Output widget collecting it. False if there's none. */
  function intercept(msg) {
    const type  = msg.header.msg_type;
    const model = captures.findLast(c => c.msgId === msg.parent_header?.msg_id)?.model;
    if (!model || !Renderers.OutputArea.TYPES.includes(type)) return false;
    if (type === 'clear_output') {
      model.clearFirst = msg.content.wait;
      if (!msg.content.wait) model.outputs = [];
    } else {
      if (model.clearFirst) model.outputs = [];
      model.clearFirst = false;
      model.outputs.push({ output_type: type, ...msg.content });
    }
    for (const update of model.views) update({ message: msg });
    return true;
  }

  // ── Messages to the kernel ─────────────────────────────────────────────

  // Whatever a control's code shows outside an Output widget goes under the
  // cell the control is in.
  function handlers(el, onDone) {
    const area = Renderers.OutputArea.around(el);
    const show = Object.fromEntries(Renderers.OutputArea.TYPES.map(type => [type, msg => area?.add(msg)]));
    return { ...show, onDone };
  }

  // One value at a time: while the kernel works on one, only the newest waits.
  function send(model, value, el) {
    if (!kernel?.connected) return;
    if (model.inflight) { model.queued = { value, el }; return; }
    model.inflight = true;
    kernel.sendWidget(model.id, { value }, handlers(el, () => {
      model.inflight = false;
      const next = model.queued;
      model.queued = null;
      if (next) send(model, next.value, next.el);
    }));
  }

  function set(model, key, value, el) {
    model.state[key] = value;
    for (const update of model.views) update({ [key]: value });
    // Links can also change things that only matter here, such as a limit.
    if (key === 'value' || key === 'index') send(model, value, el);
    followLinks(model, key, el);
  }

  // jslink and jsdlink: the page keeps two controls the same.
  function followLinks(model, key, el) {
    for (const link of models.values()) {
      if (link.name !== 'Link' && link.name !== 'DirectionalLink') continue;
      const ends = [link.state.source, link.state.target];
      if (link.name === 'Link') ends.push(link.state.source);
      for (let i = 0; i + 1 < ends.length; i++) {
        const [from, to] = [ends[i], ends[i + 1]];
        const other = to && find(to[0]);
        if (!other || find(from?.[0]) !== model || from[1] !== key) continue;
        if (JSON.stringify(other.state[to[1]]) !== JSON.stringify(model.state[key])) {
          set(other, to[1], model.state[key], el);
        }
      }
    }
  }

  const find = (ref) => models.get(String(ref ?? '').replace(REF, ''));

  // ── Small DOM helpers ──────────────────────────────────────────────────

  function make(tag, props = {}, ...children) {
    const el = Object.assign(document.createElement(tag), props);
    el.append(...children);
    return el;
  }

  const LAYOUT = ['width', 'height', 'min_width', 'max_width', 'min_height', 'max_height', 'margin', 'padding',
    'display', 'visibility', 'overflow', 'order', 'flex', 'flex_flow', 'align_items', 'align_self', 'align_content',
    'justify_content', 'justify_items', 'border_top', 'border_right', 'border_bottom', 'border_left', 'grid_area',
    'grid_row', 'grid_column', 'grid_gap', 'grid_auto_flow', 'grid_auto_rows', 'grid_auto_columns',
    'grid_template_areas', 'grid_template_rows', 'grid_template_columns'];

  function applyLayout(el, model) {
    const layout = find(model.state.layout);
    if (!layout) return;
    const apply = () => {
      for (const key of LAYOUT) {
        const css = key.replaceAll('_', '-');
        if (layout.state[key] != null) el.style.setProperty(css, layout.state[key]);
        else el.style.removeProperty(css);
      }
    };
    layout.views.push(apply);
    apply();
  }

  // The part of d3's number formats that notebooks use: d, .2f, .3g, .1e, .0%, ','
  function format(value, spec) {
    const [, comma, digits, type] = /^(,?)(?:\.(\d+))?([a-z%]?)$/.exec(spec ?? '') ?? [];
    let text = String(value);
    if (type === 'd') text = value.toFixed(0);
    else if (type === 'f') text = value.toFixed(digits ?? 6);
    else if (type === 'e') text = value.toExponential(digits ?? 6);
    else if (type === '%') text = `${(value * 100).toFixed(digits ?? 6)}%`;
    else if (digits !== undefined) text = String(Number(value.toPrecision(Math.max(1, digits))));
    return comma ? text.replace(/^-?\d+/, whole => Number(whole).toLocaleString('en-US')) : text;
  }

  /** A row with the control's description in front of it. */
  function row(model, ...controls) {
    const label = make('label', { className: 'widget-label' });
    const el = make('div', { className: 'widget-row' }, label, ...controls);
    const input = controls.find(c => c.matches('input, select, textarea, progress'));
    if (input) { input.id = `widget-${model.id}-${model.views.length}`; label.htmlFor = input.id; }
    show(model, () => {
      label.textContent = label.title = model.state.description ?? '';
      label.hidden = !label.textContent;
      const width = find(model.state.style)?.state.description_width;
      label.style.width = width === 'initial' ? 'auto' : width || '';
      for (const c of controls) if ('disabled' in c) c.disabled = Boolean(model.state.disabled);
    });
    applyLayout(el, model);
    return el;
  }

  /** Draw now, and again whenever the model changes. */
  function show(model, update) {
    model.views.push(update);
    update({});
  }

  // ── Controls ───────────────────────────────────────────────────────────

  function slider(model, { ends = 1, min, max, step, read, write, text }) {
    const readout = make('output', { className: 'widget-readout' });
    const inputs = Array.from({ length: ends }, () => make('input', { type: 'range' }));
    const values = () => inputs.map(i => Number(i.value));
    const showText = () => { readout.textContent = text(write(values())); };
    const commit = (event) => set(model, model.key, write(values()), event.target);
    inputs.forEach((input, n) => {
      input.addEventListener('input', (event) => {
        // The two ends of a range can meet but not cross.
        if (ends === 2) {
          const other = Number(inputs[1 - n].value);
          input.value = n ? Math.max(input.value, other) : Math.min(input.value, other);
        }
        showText();
        if (model.state.continuous_update !== false) commit(event);
      });
      input.addEventListener('change', (event) => {
        if (model.state.continuous_update === false) commit(event);
      });
    });
    if (ends === 2) inputs.forEach((input, n) => input.setAttribute('aria-label', n ? 'Highest' : 'Lowest'));
    const el = row(model, ...inputs, readout);
    show(model, () => {
      const now = read();
      inputs.forEach((input, n) => {
        Object.assign(input, { min: min(), max: max(), step: step() });
        input.value = now[n];
      });
      readout.hidden = model.state.readout === false;
      showText();
    });
    return el;
  }

  function numberSlider(model, ends = 1) {
    const s = model.state, one = ends === 1;
    return slider(model, {
      ends, min: () => s.min, max: () => s.max, step: () => s.step ?? 'any',
      read: () => (one ? [s.value] : s.value), write: v => (one ? v[0] : v),
      text: v => [v].flat().map(n => format(n, s.readout_format)).join(' – '),
    });
  }

  function logSlider(model) {
    const s = model.state;
    return slider(model, {
      min: () => s.min, max: () => s.max, step: () => s.step,
      read: () => [Math.log(s.value) / Math.log(s.base)], write: v => s.base ** v[0],
      text: v => format(v, s.readout_format),
    });
  }

  function optionSlider(model, ends = 1) {
    const s = model.state, one = ends === 1;
    return slider(model, {
      ends, min: () => 0, max: () => s._options_labels.length - 1, step: () => 1,
      read: () => (one ? [s.index ?? 0] : s.index), write: v => (one ? v[0] : v),
      text: v => [v].flat().map(i => s._options_labels[i]).join(' – '),
    });
  }

  function numberBox(model, whole) {
    const input = make('input', { type: 'number' });
    input.addEventListener('change', () => {
      const { min, max, value } = model.state;
      let next = whole ? Math.round(input.valueAsNumber) : input.valueAsNumber;
      if (!Number.isFinite(next)) { input.value = value; return; }
      next = Math.min(Math.max(next, min ?? -Infinity), max ?? Infinity);
      set(model, 'value', next, input);
    });
    const el = row(model, input);
    show(model, () => {
      const { min, max, step, value } = model.state;
      Object.assign(input, { min: min ?? '', max: max ?? '', step: step ?? (whole ? 1 : 'any') });
      input.value = value;
    });
    return el;
  }

  function checkbox(model) {
    const box = make('input', { type: 'checkbox' }), words = make('span');
    box.addEventListener('change', () => set(model, 'value', box.checked, box));
    const el = make('label', { className: 'widget-row widget-check' }, box, words);
    show(model, () => {
      box.checked = Boolean(model.state.value);
      box.disabled = Boolean(model.state.disabled);
      words.textContent = model.state.description ?? '';
    });
    applyLayout(el, model);
    return el;
  }

  function dropdown(model, many = false) {
    const list = make('select', { multiple: many });
    list.addEventListener('change', () => {
      const chosen = [...list.selectedOptions].map(o => Number(o.value));
      set(model, 'index', many ? chosen : chosen[0], list);
    });
    const el = row(model, list);
    show(model, (changes) => {
      const s = model.state;
      if (!list.options.length || '_options_labels' in changes) {
        list.replaceChildren(...s._options_labels.map((text, i) => make('option', { value: i, textContent: text })));
      }
      if (many || model.name === 'Select') list.size = s.rows ?? 5;
      const chosen = [s.index].flat();
      [...list.options].forEach((option, i) => { option.selected = chosen.includes(i); });
      if (!many && s.index == null) list.selectedIndex = -1;
    });
    return el;
  }

  function choices(model, asButtons) {
    const group = make('div', { className: asButtons ? 'widget-choices' : 'widget-radios' });
    group.setAttribute('role', 'group');
    const el = row(model, group);
    const name = `widget-${model.id}-${model.views.length}`;
    show(model, (changes) => {
      const s = model.state;
      if (!group.children.length || '_options_labels' in changes) {
        group.replaceChildren(...s._options_labels.map((text, i) => {
          if (asButtons) {
            const button = make('button', { type: 'button', className: 'widget-button', textContent: text });
            button.addEventListener('click', () => set(model, 'index', i, button));
            return button;
          }
          const radio = make('input', { type: 'radio', name });
          radio.addEventListener('change', () => set(model, 'index', i, radio));
          return make('label', { className: 'widget-check' }, radio, make('span', { textContent: text }));
        }));
      }
      [...group.children].forEach((child, i) => {
        const control = asButtons ? child : child.firstChild;
        control.disabled = Boolean(s.disabled);
        if (asButtons) child.setAttribute('aria-pressed', i === s.index);
        else control.checked = i === s.index;
      });
    });
    return el;
  }

  function button(model, toggle) {
    const el = make('button', { type: 'button' });
    let working = false;
    const draw = () => {
      const s = model.state, style = find(s.style)?.state ?? {};
      el.className = `widget-button ${s.button_style ? `widget-${s.button_style}` : ''}`;
      el.textContent = s.description || (s.icon ? s.icon : '');
      el.title = s.tooltip ?? '';
      el.disabled = Boolean(s.disabled) || working;
      el.style.backgroundColor = style.button_color ?? '';
      if (toggle) el.setAttribute('aria-pressed', Boolean(s.value));
    };
    el.addEventListener('click', () => {
      if (toggle) { set(model, 'value', !model.state.value, el); return; }
      if (!kernel?.connected) return;
      // One click at a time: what it starts can take a while.
      working = true;
      draw();
      kernel.sendWidget(model.id, { click: true }, handlers(el, () => { working = false; draw(); }));
    });
    show(model, draw);
    applyLayout(el, model);
    return el;
  }

  function play(model) {
    const el = make('button', { type: 'button', className: 'widget-button' });
    let timer = null;
    const stop = () => { clearInterval(timer); timer = null; draw(); };
    const draw = () => {
      el.textContent = timer ? '❚❚ Pause' : '▶ Play';
      el.disabled = Boolean(model.state.disabled);
    };
    el.addEventListener('click', () => {
      if (timer) { stop(); return; }
      timer = setInterval(() => {
        const s = model.state, next = s.value + s.step;
        if (!el.isConnected || !kernel?.connected || (next > s.max && !s.repeat)) { stop(); return; }
        if (!model.inflight) set(model, 'value', next > s.max ? s.min : next, el);
      }, Math.max(50, model.state.interval));
      draw();
    });
    show(model, draw);
    applyLayout(el, model);
    return el;
  }

  function progress(model) {
    const bar = make('progress');
    const el = row(model, bar);
    show(model, () => {
      const { min, max, value } = model.state;
      bar.max = (max - min) || 1;
      bar.value = value - min;
    });
    return el;
  }

  function html(model) {
    const inner = make('div', { className: 'output-html' });
    const el = row(model, inner);
    show(model, () => {
      Renderers.setHtml(inner, model.state.value ?? '');
      if (model.name === 'HTMLMath') Renderers.typesetMath(inner);
    });
    return el;
  }

  function label(model) {
    const words = make('span');
    const el = row(model, words);
    show(model, () => { words.textContent = model.state.value ?? ''; Renderers.typesetMath(words); });
    return el;
  }

  function valid(model) {
    const mark = make('span');
    const el = row(model, mark);
    show(model, () => { mark.textContent = model.state.value ? '✓' : `✗ ${model.state.readout ?? ''}`; });
    return el;
  }

  function typing(model) {
    const box = make(model.name === 'Textarea' ? 'textarea' : 'input', { title: "Typing text isn't possible here" });
    const el = row(model, box);
    show(model, () => { box.value = model.state.value ?? ''; box.disabled = true; });
    return el;
  }

  function output(model) {
    const el = make('div', { className: 'widget-output' });
    const area = new Renderers.OutputArea(el);
    show(model, (changes) => {
      if (changes.message) { area.add(changes.message); return; }
      if (Object.keys(changes).length && !('outputs' in changes)) return;
      el.replaceChildren();
      for (const out of model.outputs) area.addOutput(out);
    });
    applyLayout(el, model);
    return el;
  }

  // ── Containers ─────────────────────────────────────────────────────────

  function box(model, className) {
    const el = make('div', { className });
    show(model, (changes) => {
      if (!('children' in changes) && Object.keys(changes).length) return;
      el.replaceChildren(...(model.state.children ?? []).map(render));
      if (model.state.box_style) el.classList.add(`widget-${model.state.box_style}`);
    });
    applyLayout(el, model);
    return el;
  }

  // Which one is open is the page's business; the kernel isn't told.
  function tabs(model) {
    const heads = make('div', { className: 'widget-choices' }), bodies = make('div');
    const el = make('div', { className: 'widget-vbox' }, heads, bodies);
    let open = model.state.selected_index ?? 0;
    const draw = () => {
      [...heads.children].forEach((head, i) => head.setAttribute('aria-pressed', i === open));
      [...bodies.children].forEach((body, i) => { body.hidden = i !== open; });
    };
    show(model, (changes) => {
      if ('selected_index' in changes) open = changes.selected_index ?? 0;
      if (!heads.children.length || 'children' in changes || 'titles' in changes) {
        const { children = [], titles = [] } = model.state;
        heads.replaceChildren(...children.map((_, i) => {
          const head = make('button', { type: 'button', className: 'widget-button', textContent: titles[i] || i + 1 });
          head.addEventListener('click', () => { open = i; draw(); });
          return head;
        }));
        bodies.replaceChildren(...children.map(child => make('div', {}, render(child))));
      }
      draw();
    });
    applyLayout(el, model);
    return el;
  }

  function accordion(model) {
    const el = make('div', { className: 'widget-vbox' });
    show(model, (changes) => {
      if (Object.keys(changes).length && !('children' in changes || 'titles' in changes)) return;
      const { children = [], titles = [], selected_index: open } = model.state;
      el.replaceChildren(...children.map((child, i) => make('details', { open: i === open },
        make('summary', { textContent: titles[i] || i + 1 }), render(child))));
    });
    applyLayout(el, model);
    return el;
  }

  const KINDS = {
    IntSlider: numberSlider, FloatSlider: numberSlider, FloatLogSlider: logSlider,
    IntRangeSlider: m => numberSlider(m, 2), FloatRangeSlider: m => numberSlider(m, 2),
    SelectionSlider: optionSlider, SelectionRangeSlider: m => optionSlider(m, 2),
    IntText: m => numberBox(m, true), BoundedIntText: m => numberBox(m, true),
    FloatText: m => numberBox(m, false), BoundedFloatText: m => numberBox(m, false),
    Checkbox: checkbox, ToggleButton: m => button(m, true), Button: m => button(m, false),
    Dropdown: m => dropdown(m), Select: m => dropdown(m), SelectMultiple: m => dropdown(m, true),
    RadioButtons: m => choices(m, false), ToggleButtons: m => choices(m, true),
    Play: play, IntProgress: progress, FloatProgress: progress, Valid: valid,
    HTML: html, HTMLMath: html, Label: label, Output: output,
    Text: typing, Textarea: typing, Combobox: typing, Password: typing,
    Box: m => box(m, 'widget-hbox'), HBox: m => box(m, 'widget-hbox'), VBox: m => box(m, 'widget-vbox'),
    GridBox: m => box(m, 'widget-grid'), Tab: tabs, Accordion: accordion,
  };

  function render(ref) {
    const model = find(ref);
    const draw  = model && Object.hasOwn(KINDS, model.name) && KINDS[model.name];
    if (!draw) {
      return make('p', { className: 'widget-missing', textContent: model
        ? `This page can't show this kind of control (${model.name}).`
        : 'Run this cell to use its controls.' });
    }
    model.key = /^Selection/.test(model.name) ? 'index' : 'value';
    return draw(model);
  }

  // ── Starting and stopping ──────────────────────────────────────────────

  function attach(client) { kernel = client; }

  /** The kernel is gone, and the variables behind every control with it. */
  function detach() {
    models.clear();
    captures = [];
    for (const el of document.querySelectorAll('.output-widget')) el.inert = true;
  }

  return { VIEW, attach, detach, onComm, intercept, render, has: id => models.has(id), format };
})();
