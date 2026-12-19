const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(
  path.resolve(__dirname, '../../skinali/pict/static/skinali/js/admin-ai-import.js'), 'utf8',
);

const proxySource = fs.readFileSync(
  path.resolve(__dirname, '../../skinali/sitecontent/static/sitecontent/js/admin-proxy-check.js'), 'utf8',
);

function openEditor({
  settings = false, modelSettings = false, importAvailable = true, modelsAvailable = true, savedContext = '',
  applyAI, proxyConfigured = true,
} = {}) {
  const elements = new Map();
  function get(id) {
    if (!elements.has(id)) {
      const listeners = new Map();
      const attributes = new Map();
      const classes = new Set();
      elements.set(id, {
        files: [],
        children: [],
        append(...items) { this.children.push(...items); },
        replaceChildren(...items) { this.children = items; },
        value: '',
        dataset: {},
        style: {},
        clientWidth: 200,
        clientHeight: 22,
        offsetHeight: 24,
        rows: 7,
        get scrollHeight() { return Math.max(this.rows, this.value.split('\n').length) * 18 + 4; },
        classList: {
          toggle(name, enabled) {
            if (enabled) {
              classes.add(name);
            } else {
              classes.delete(name);
            }
          },
          contains(name) { return classes.has(name); },
        },
        hasAttribute(name) { return attributes.has(name); },
        getAttribute(name) { return attributes.get(name) ?? null; },
        setAttribute(name, value) { attributes.set(name, value); },
        removeAttribute(name) { attributes.delete(name); },
        getBoundingClientRect() { return {width: this.clientWidth}; },
        cloneNode() {
          const clone = get(id + ':measure');
          clone.style = {...this.style};
          return clone;
        },
        after() {},
        focus(options) { this.focusOptions = options; },
        addEventListener(type, handler) {
          listeners.set(type, [...(listeners.get(type) ?? []), handler]);
        },
        fire(type, event) {
          return listeners.get(type)?.map((handler) => handler(event)).at(-1);
        },
        querySelector(selector) { return get(id + ':' + selector); },
        querySelectorAll() { return []; },
        showModal() { this.open = true; },
        close() { this.open = false; },
      });
    }
    return elements.get(id);
  }
  const panel = get('pict-ai-import');
  panel.dataset = {generateUrl: '/generate/', contextUrl: '/context/'};
  panel.closest = () => ({elements: {csrfmiddlewaretoken: {value: 'token'}}});
  get('pict-ai-controls').hidden = true;
  const defaultForm = get('pict-ai-default-model-form');
  const defaultRadios = [get('default-model-1'), get('default-model-2')];
  defaultRadios[0].value = '1';
  defaultRadios[1].value = '2';
  defaultRadios[0].checked = true;
  defaultRadios[1].checked = false;
  defaultForm.action = '/settings/';
  defaultForm.querySelectorAll = () => defaultRadios;
  const proxyForm = get('pict-ai-proxy-toggle');
  const checkForm = get('admin-proxy-check-form');
  const checkUrl = get('admin-proxy-check-url');
  checkForm.action = '/settings/';
  checkForm.dataset.editButton = 'pict-ai-edit-proxy';
  get('admin-proxy-check').dataset.timeout = '10';
  checkUrl.placeholder = 'https://httpbin.org/status/200';
  checkUrl.value = checkUrl.placeholder;
  const proxyEnabled = get('proxy-enabled');
  proxyForm.action = '/settings/';
  proxyForm.elements = {proxy_enabled: proxyEnabled};
  const contextField = get('id_context');
  contextField.value = savedContext;
  const contextForm = get('pict-ai-context-settings');
  contextForm.elements = {context: contextField};
  get('pict-ai-settings').dataset = {contextUrl: '/context/', generateUrl: '/generate/'};
  get('pict-ai-test-form').reset = () => {};
  const previewButton = get('pict-ai-show-context');
  previewButton.value = 'Показать полный контекст';
  previewButton.setAttribute('aria-expanded', 'false');
  get('pict-ai-context-preview').hidden = true;
  const modelForm = get('pict-ai-model-settings');
  if (modelSettings) {
    const templates = {
      gemini: {contents: [], generationConfig: {responseMimeType: 'application/json'}},
      chat_completions: {model: '<идентификатор модели>', messages: [], response_format: {type: 'json_object'}},
    };
    modelForm.elements = {
      api_type: get('api-type'), model_id: get('model-id'), request_body: get('request-body'),
      base_url: get('base-url'), api_key: get('api-key'),
    };
    modelForm.elements.request_body.closest = () => get('request-body-details');
    get('pict-ai-request-body-templates').textContent = JSON.stringify(templates);
    if (modelSettings === 'add') {
      modelForm.elements.api_type.value = 'gemini';
      modelForm.elements.request_body.value = JSON.stringify(templates.gemini, null, 2);
    } else {
      modelForm.setAttribute('data-saved-key', '');
      modelForm.elements.api_type.value = 'chat_completions';
      modelForm.elements.base_url.value = 'https://api.example.com/v1';
      modelForm.elements.api_key.value = 'saved-test-key';
      modelForm.elements.request_body.value = JSON.stringify({...templates.chat_completions, temperature: 0.3});
    }
  }
  class TestFormData extends Map {
    append(key, value) { this.set(key, [...(this.get(key) || []), value]); }
    getAll(key) { return this.get(key) || []; }
    constructor(form) {
      super();
      if (form === proxyForm) {
        this.set('section', 'proxy_enabled');
        if (proxyEnabled.checked && !proxyEnabled.disabled) {
          this.set('proxy_enabled', '1');
        }
      } else if (form === checkForm) {
        this.set('section', 'proxy_check');
        this.set('proxy_check_url', checkUrl.value);
      } else if (form === defaultForm) {
        this.set('section', 'default_model');
        const selected = defaultRadios.find((radio) => radio.checked && !radio.disabled);
        if (selected) {
          this.set('default_model', selected.value);
        }
      } else if (form === contextForm) {
        this.set('context', contextField.value);
      }
    }
  }
  const responses = [];
  const applied = [];
  const timers = new Map();
  vm.runInNewContext(source + '\n' + proxySource, {
    document: {createElement: (tag) => get(Symbol(tag)), getElementById: (id) => {
      if ((id === 'pict-ai-import' && (settings || modelSettings)) ||
          (id === 'pict-ai-settings' && !settings) ||
          (id === 'pict-ai-model-settings' && !modelSettings) ||
          (id === 'pict-ai-model' && !modelsAvailable) ||
          (id === 'admin-proxy-check-form' && (!settings || !proxyConfigured))) {
        return null;
      }
      return get(id);
    }},
    window: {
      addEventListener() {},
      pictApplyImportProposal: importAvailable ? (proposal) => applied.push(proposal) : undefined,
      pictApplyAIProposal: applyAI,
    },
    fetch: (url, options) => new Promise((resolve, reject) => responses.push({url, options, resolve, reject})),
    setTimeout(callback, delay) { timers.set(callback, delay); return callback; },
    clearTimeout(callback) { timers.delete(callback); },
    FormData: TestFormData,
    AbortController,
  });
  return {get, responses, applied, timers};
}

const photo = {name: '00887_flowers.jpg'};

function activate(editor) {
  const enabled = editor.get('pict-ai-enabled');
  enabled.checked = true;
  enabled.fire('change');
  const model = editor.get('pict-ai-model');
  model.value = '7';
  model.fire('change');
  return editor.get('id_photo');
}

const flush = () => new Promise(setImmediate);
const respond = (call, body) => call.resolve({ok: true, json: async () => body});

test('AI sends the selected photo once and applies the proposal through JSON import', async () => {
  const editor = openEditor();
  const upload = activate(editor);
  assert.equal(editor.responses.length, 0);
  upload.files = [photo];
  upload.fire('change', {isTrusted: false});
  assert.equal(editor.responses.length, 0);
  upload.fire('change', {isTrusted: true});
  const [call] = editor.responses;
  assert.equal(call.url, '/generate/');
  assert.equal(call.options.body.get('image'), photo);
  assert.equal(call.options.body.get('model'), '7');
  assert.equal(call.options.body.has('fields'), false);
  assert.equal(call.options.headers['X-CSRFToken'], 'token');
  const status = editor.get('pict-ai-status');
  assert.equal(status.textContent, 'Анализируем изображение…');
  assert.equal(status.classList.contains('pict-ai-pending'), true);
  const proposal = {values: {alt: 'Цветы'}, errors: {}};
  respond(call, proposal);
  await flush();
  assert.deepEqual(editor.applied, [proposal]);
  assert.match(status.textContent, /Подставлено значений: 1/);
  assert.equal(status.classList.contains('pict-ai-pending'), false);
});

test('test diagnostics show partial JSON, a token limit and a collapsible plain-text API response', async () => {
  const {get, responses} = openEditor({settings: true});
  const form = get('pict-ai-test-form');
  get('pict-ai-test-dialog').showModal();
  const send = () => form.fire('submit', {preventDefault() {}});
  const pending = send();
  responses[0].resolve({ok: false, json: async () => ({
    error: 'Ошибка JSON', raw: '{"alt":', diagnostics: {
      http_status: 200, elapsed_ms: 4320, input_tokens: 341, output_tokens: 256,
      finish_reason: 'length', json_valid: false, accepted_fields: 0, requested_fields: 3,
      response_body: '{"content":"<b>Ответ</b>"}',
    },
  })});
  await pending;
  assert.equal(get('pict-ai-test-output').hidden, false);
  assert.equal(get('pict-ai-http-status').textContent, 200);
  assert.equal(get('pict-ai-elapsed').textContent, '4,32 с');
  assert.equal(get('pict-ai-input-tokens').textContent, '341');
  assert.equal(get('pict-ai-output-tokens').textContent, '256');
  assert.equal(get('pict-ai-finish-reason').textContent, 'length');
  assert.equal(get('pict-ai-token-limit').hidden, false);
  assert.equal(get('pict-ai-json-valid').textContent, 'Нет');
  assert.equal(get('pict-ai-accepted-fields').textContent, '0 из 3');
  assert.equal(get('pict-ai-raw-answer').textContent, '{"alt":');
  assert.equal(get('pict-ai-response-body').textContent, '{"content":"<b>Ответ</b>"}');
  const details = get('pict-ai-response-details');
  assert.equal(details.hidden, false);
  assert.equal(details.open, false);
  details.open = true;
  const retry = send();
  respond(responses[1], {
    raw: '{}', values: {}, errors: {}, new_tags: [],
    diagnostics: {json_valid: true, output_tokens: 0, requested_fields: 1, accepted_fields: 0},
  });
  await retry;
  assert.equal(get('pict-ai-token-limit').hidden, true);
  assert.equal(get('pict-ai-input-tokens').textContent, '—');
  assert.equal(get('pict-ai-output-tokens').textContent, '0');
  assert.equal(get('pict-ai-json-valid').textContent, 'Да');
  assert.equal(details.open, false);
  assert.equal(details.hidden, true);
  assert.equal(get('pict-ai-response-body').textContent, '');
  const denied = send();
  responses[2].resolve({ok: false, json: async () => ({
    error: 'Нет доступа', diagnostics: {http_status: 403, response_body: 'Forbidden'},
  })});
  await denied;
  assert.equal(get('pict-ai-model-answer').hidden, true);
  assert.equal(get('pict-ai-json-valid').textContent, '—');
  assert.equal(get('pict-ai-http-status').textContent, 403);
  assert.equal(get('pict-ai-response-body').textContent, 'Forbidden');
  assert.equal(get('pict-ai-test-status').textContent, 'Нет доступа');
});

test('model testing removes the pending indicator after a response or after closing the dialog', async () => {
  const editor = openEditor({settings: true});
  const dialog = editor.get('pict-ai-test-dialog');
  const form = editor.get('pict-ai-test-form');
  const status = editor.get('pict-ai-test-status');
  const submitEvent = {preventDefault() {}};
  const result = {raw: '{}', values: {}, errors: {}, new_tags: []};
  dialog.showModal();
  const testing = form.fire('submit', submitEvent);
  assert.equal(status.textContent, 'Отправляем изображение модели…');
  assert.equal(status.classList.contains('pict-ai-pending'), true);
  respond(editor.responses[0], result);
  await testing;
  assert.equal(status.textContent, 'Ответ получен.');
  assert.equal(status.classList.contains('pict-ai-pending'), false);

  const closing = form.fire('submit', submitEvent);
  assert.equal(status.classList.contains('pict-ai-pending'), true);
  dialog.querySelector('[data-close-dialog]').fire('click');
  assert.equal(dialog.open, false);
  dialog.fire('close');
  const pendingRequest = editor.responses[1];
  assert.equal(pendingRequest.options.signal.aborted, true);
  assert.equal(status.hidden, true);
  assert.equal(status.classList.contains('pict-ai-pending'), false);
  respond(pendingRequest, result);
  await closing;
  assert.equal(status.hidden, true);
});

test('AI does not send the photo if the script that fills the form is missing', () => {
  const editor = openEditor({importAvailable: false});
  const upload = activate(editor);
  upload.files = [photo];
  upload.fire('change', {isTrusted: true});
  assert.equal(editor.responses.length, 0);
  assert.match(editor.get('pict-ai-status').textContent, /Автозаполнение не загрузилось/);
});

test('changing the photo discards the obsolete API result', async () => {
  const editor = openEditor();
  const upload = activate(editor);
  upload.files = [photo];
  upload.fire('change', {isTrusted: true});
  upload.files = [{name: '00888_leaves.jpg'}];
  upload.fire('change', {isTrusted: true});
  assert.equal(editor.responses[0].options.signal.aborted, true);
  respond(editor.responses[0], {values: {alt: 'Первое фото'}});
  respond(editor.responses[1], {values: {alt: 'Второе фото'}});
  await flush();
  assert.deepEqual(editor.applied, [{values: {alt: 'Второе фото'}}]);
});

test('saving the shared context precedes regeneration of the attached image', async () => {
  const editor = openEditor();
  const upload = activate(editor);
  upload.files = [photo];
  editor.get('pict-ai-edit-context').fire('click');
  respond(editor.responses[0], {context: 'Сохранённый\nтекст.'});
  await flush();
  const textarea = editor.get('pict-ai-context-text');
  assert.equal(textarea.value, 'Сохранённый\nтекст.');
  assert.equal(textarea.style.height, '42px');
  assert.equal(textarea.focusOptions.preventScroll, true);
  textarea.value = 'Новые правила.';
  editor.get('pict-ai-save-regenerate').fire('click');
  const save = editor.responses[1];
  assert.equal(save.url, '/context/');
  assert.equal(save.options.body.get('context'), 'Новые правила.');
  assert.equal(editor.responses.length, 2);
  respond(save, {context: textarea.value});
  await flush();
  assert.equal(editor.get('pict-ai-context-dialog').open, false);
  assert.equal(editor.responses[2].url, '/context/?fields=1');
  respond(editor.responses[2], {fields: {alt: 'Описание', tags: 'Теги'}});
  await flush();
  assert.equal(editor.get('pict-ai-fields-dialog').open, true);
  editor.get('pict-ai-generate-selected').fire('click');
  assert.equal(editor.responses[3].url, '/generate/');
  assert.equal(editor.responses[3].options.body.get('image'), photo);
  assert.deepEqual(editor.responses[3].options.body.getAll('fields'), ['alt', 'tags']);
});

test('regeneration sends only checked fields and ignores empty or cancelled selections', async () => {
  const choices = [];
  const editor = openEditor({applyAI: (proposal, fields) => choices.push({proposal, fields: [...fields]})});
  const {get, responses} = editor;
  const upload = activate(editor);
  upload.files = [photo];
  const dialog = get('pict-ai-fields-dialog');
  const regenerate = get('pict-ai-regenerate');
  const fields = {alt: 'Описание', tags: 'Теги', seo_title: 'SEO-title'};
  const open = async (available = fields) => {
    const loading = regenerate.fire('click');
    assert.equal(responses.at(-1).url, '/context/?fields=1');
    respond(responses.at(-1), {fields: available});
    await loading;
  };
  await open();
  assert.equal(dialog.open, true);
  dialog.querySelector('[data-close-dialog]').fire('click');
  assert.equal(dialog.open, false);
  await open({});
  assert.equal(dialog.open, false);
  assert.match(get('pict-ai-status').textContent, /Нет доступных полей/);
  await open();
  const all = get('pict-ai-all-fields');
  const submit = get('pict-ai-generate-selected');
  const list = get('pict-ai-field-list');
  assert.equal(list.children.length, 3);
  assert.equal(all.checked, true);
  all.checked = false;
  all.fire('change');
  assert.equal(submit.disabled, true);
  submit.fire('click');
  assert.equal(responses.length, 3);
  list.children[2].children[0].checked = true;
  list.fire('change');
  assert.equal(submit.disabled, false);
  assert.equal(all.indeterminate, true);
  submit.fire('click');
  assert.equal(dialog.open, false);
  assert.equal(responses[3].url, '/generate/');
  assert.deepEqual(responses[3].options.body.getAll('fields'), ['seo_title']);
  respond(responses[3], {values: {seo_title: 'Цветы'}, errors: {}});
  await flush();
  assert.deepEqual(choices, [{proposal: {values: {seo_title: 'Цветы'}, errors: {}}, fields: ['seo_title']}]);
  assert.equal(editor.applied.length, 0);

  const checked = () => list.children.map((label) => label.children[0])
    .filter((input) => input.checked).map((input) => input.value);
  await open({seo_title: 'SEO-title', color: 'Цвет', alt: 'Описание'});
  assert.deepEqual(checked(), ['seo_title']);
  assert.equal(all.checked, false);
  assert.equal(all.indeterminate, true);
  assert.equal(submit.disabled, false);
  all.checked = true;
  all.fire('change');
  dialog.querySelector('[data-close-dialog]').fire('click');

  await open({alt: 'Описание'});
  assert.deepEqual(checked(), []);
  assert.equal(submit.disabled, true);
  dialog.querySelector('[data-close-dialog]').fire('click');
  await open();
  assert.deepEqual(checked(), ['seo_title']);
  list.children[0].children[0].checked = true;
  list.fire('change');
  submit.fire('click');
  assert.deepEqual(responses.at(-1).options.body.getAll('fields'), ['alt', 'seo_title']);
  respond(responses.at(-1), {values: {}, errors: {}});
  await flush();
  await open();
  assert.deepEqual(checked(), ['alt', 'seo_title']);
  dialog.querySelector('[data-close-dialog]').fire('click');

  upload.files = [{name: 'next.jpg'}];
  upload.fire('change', {isTrusted: false});
  await open();
  assert.deepEqual(checked(), Object.keys(fields));
  assert.equal(all.checked, true);
  assert.equal(all.indeterminate, false);
});

test('proxy dialog opens and the checkbox persists its state without reloading settings', async () => {
  const editor = openEditor({settings: true});
  editor.get('pict-ai-edit-proxy').fire('click');
  assert.equal(editor.get('pict-ai-proxy-dialog').open, true);

  const proxyEnabled = editor.get('proxy-enabled');
  proxyEnabled.checked = true;
  const pending = proxyEnabled.fire('change');
  assert.equal(proxyEnabled.disabled, true);
  const [call] = editor.responses;
  assert.equal(call.url, '/settings/');
  assert.equal(call.options.body.get('proxy_enabled'), '1');
  respond(call, {proxy_enabled: true});
  await pending;
  assert.equal(proxyEnabled.disabled, false);
  assert.equal(proxyEnabled.checked, true);
  assert.equal(editor.get('pict-ai-proxy-status').textContent, 'Прокси включён.');
});

test('proxy check submits only its own URL, shows timing and clears the result after editing', async () => {
  const {get, responses, timers} = openEditor({settings: true});
  const check = () => get('admin-proxy-check-form').fire('submit', {preventDefault() {}});
  const input = get('admin-proxy-check-url');
  const status = get('admin-proxy-check-status');
  const button = get('admin-check-proxy');
  input.value = 'https://check.example.com/ready';
  const pending = check();
  await check();
  assert.equal(responses.length, 1);
  const [call] = responses;
  assert.equal(call.url, '/settings/');
  assert.equal(call.options.method, 'POST');
  assert.deepEqual([...call.options.body], [['section', 'proxy_check'], ['proxy_check_url', input.value]]);
  assert.equal(status.dataset.state, 'pending');
  assert.equal(button.disabled, true);
  assert.equal(input.readOnly, true);
  assert.equal(get('pict-ai-edit-proxy').disabled, true);
  respond(call, {working: true, http_status: 200, elapsed_ms: 375, proxy_check_url: input.value});
  await pending;
  assert.equal(status.textContent, 'Прокси работает · HTTP 200 · 0,375 с');
  assert.equal(status.dataset.state, 'success');
  assert.equal(button.disabled, false);
  assert.equal(input.readOnly, false);
  assert.equal(get('pict-ai-edit-proxy').disabled, false);
  assert.equal(timers.size, 0);
  input.value = '';
  input.fire('input');
  assert.equal(status.hidden, true);
  const retry = check();
  assert.equal(responses[1].options.body.get('proxy_check_url'), input.placeholder);
  respond(responses[1], {working: false, error: 'Сервис проверки вернул HTTP 503.'});
  await retry;
  assert.match(status.textContent, /Проверка не пройдена.*HTTP 503/);
  assert.equal(status.dataset.state, 'error');
});

test('proxy check aborts after ten seconds and can be retried after validation or network failure', async () => {
  const {get, responses, timers} = openEditor({settings: true});
  const check = () => get('admin-proxy-check-form').fire('submit', {preventDefault() {}});
  const status = get('admin-proxy-check-status');
  const pending = check();
  const [[abort, delay]] = timers;
  assert.equal(delay, 10000);
  abort();
  assert.equal(responses[0].options.signal.aborted, true);
  responses[0].reject(new Error('AbortError'));
  await pending;
  assert.match(status.textContent, /10 секунд/);
  assert.equal(status.dataset.state, 'error');
  assert.equal(get('admin-check-proxy').disabled, false);
  const retry = check();
  responses[1].resolve({ok: false, json: async () => ({error: 'Укажите HTTPS-адрес.'})});
  await retry;
  assert.match(status.textContent, /Укажите HTTPS-адрес/);
  assert.equal(timers.size, 0);
  const empty = openEditor({settings: true, proxyConfigured: false});
  empty.get('pict-ai-edit-proxy').fire('click');
  assert.equal(empty.get('pict-ai-proxy-dialog').open, true);
  assert.equal(empty.responses.length, 0);
});

test('selecting a default model saves immediately and restores the last choice on failure', async () => {
  const editor = openEditor({settings: true});
  const form = editor.get('pict-ai-default-model-form');
  const first = editor.get('default-model-1');
  const second = editor.get('default-model-2');
  first.checked = false;
  second.checked = true;
  const saving = form.fire('change', {target: second});
  const [call] = editor.responses;
  assert.equal(call.url, '/settings/');
  assert.equal(call.options.body.get('default_model'), '2');
  assert.equal(first.disabled, true);
  respond(call, {default_model_id: 2});
  await saving;
  assert.equal(second.checked, true);
  assert.equal(second.disabled, false);

  first.checked = true;
  second.checked = false;
  const failed = form.fire('change', {target: first});
  editor.responses[1].resolve({ok: false, json: async () => ({error: 'Выберите модель из списка.'})});
  await failed;
  assert.equal(first.checked, false);
  assert.equal(second.checked, true);
  assert.equal(first.disabled, false);
  assert.equal(editor.get('pict-ai-default-model-status').textContent, 'Выберите модель из списка.');
});

test('enabling AI without saved models shows the empty state without sending a request', () => {
  const editor = openEditor({modelsAvailable: false});
  const enabled = editor.get('pict-ai-enabled');
  const controls = editor.get('pict-ai-controls');
  assert.equal(controls.hidden, true);
  enabled.checked = true;
  enabled.fire('change');
  assert.equal(controls.hidden, false);
  editor.get('id_photo').fire('change', {isTrusted: true});
  assert.equal(editor.responses.length, 0);
  enabled.checked = false;
  enabled.fire('change');
  assert.equal(controls.hidden, true);
});

test('the context fits all lines without shrinking the live field during measurement', () => {
  const editor = openEditor({settings: true, savedContext: 'Строка 1\nСтрока 2\nСтрока 3'});
  const context = editor.get('id_context');
  assert.equal(context.style.height, '60px');
  const measure = editor.get('id_context:measure');
  const getScrollHeight = Object.getOwnPropertyDescriptor(measure, 'scrollHeight').get;
  let liveHeightDuringMeasurement;
  Object.defineProperty(measure, 'scrollHeight', {
    get() {
      liveHeightDuringMeasurement = context.style.height;
      return getScrollHeight.call(this);
    },
  });
  context.value = '';
  context.fire('input');
  assert.equal(liveHeightDuringMeasurement, '60px');
  assert.equal(context.style.height, '132px');
});

test('the preview button shows, hides and reloads the full context on reopening', async () => {
  const editor = openEditor({settings: true, savedContext: 'Мои правила.'});
  const button = editor.get('pict-ai-show-context');
  const preview = editor.get('pict-ai-context-preview');
  const opening = button.fire('click');
  const [call] = editor.responses;
  assert.equal(call.url, '/context/');
  assert.equal(call.options.body.get('action'), 'preview');
  assert.equal(call.options.body.get('context'), 'Мои правила.');
  respond(call, {context: 'Мои правила.\n\ntags — ["цветы"]'});
  await opening;
  assert.equal(preview.hidden, false);
  assert.equal(preview.textContent, 'Мои правила.\n\ntags — ["цветы"]');
  assert.equal(button.value, 'Скрыть полный контекст');
  assert.equal(button.getAttribute('aria-expanded'), 'true');

  await button.fire('click');
  assert.equal(preview.hidden, true);
  assert.equal(button.value, 'Показать полный контекст');
  assert.equal(button.getAttribute('aria-expanded'), 'false');
  assert.equal(editor.responses.length, 1);

  editor.get('id_context').value = 'Обновлённые правила.';
  const reopening = button.fire('click');
  const refreshedCall = editor.responses[1];
  assert.equal(refreshedCall.options.body.get('context'), 'Обновлённые правила.');
  respond(refreshedCall, {context: 'Обновлённые правила.'});
  await reopening;
  assert.equal(preview.hidden, false);
  assert.equal(preview.textContent, 'Обновлённые правила.');
});

test('changing the URL keeps the saved key and switching API types clears it', () => {
  const editor = openEditor({modelSettings: true});
  const form = editor.get('pict-ai-model-settings');
  const {api_type: apiType, base_url: baseUrl, api_key: apiKey} = form.elements;

  form.fire('submit');
  assert.equal(apiKey.value, 'saved-test-key');
  baseUrl.value = 'https://other.example.com/v1';
  baseUrl.fire('change');
  form.fire('submit');
  assert.equal(apiKey.value, 'saved-test-key');

  apiType.value = 'gemini';
  apiType.fire('change');
  assert.equal(apiKey.value, '');

  apiKey.value = 'saved-test-key';
  apiKey.fire('input');
  form.fire('submit');
  assert.equal(apiKey.value, 'saved-test-key');
});

test('model request drafts follow the API type and reset to that API template', () => {
  const editor = openEditor({modelSettings: 'add'});
  const form = editor.get('pict-ai-model-settings');
  const {api_type: apiType, model_id: modelId, request_body: body} = form.elements;
  assert.ok(JSON.parse(body.value).contents);
  body.value = '{"generationConfig":{"temperature":0.4}}';

  apiType.value = 'chat_completions';
  apiType.fire('change');
  assert.equal(JSON.parse(body.value).response_format.type, 'json_object');
  body.value = '{"temperature":0.2}';

  apiType.value = 'gemini';
  apiType.fire('change');
  assert.equal(JSON.parse(body.value).generationConfig.temperature, 0.4);
  editor.get('pict-ai-reset-request-body').fire('click');
  assert.deepEqual(JSON.parse(body.value).generationConfig, {responseMimeType: 'application/json'});

  apiType.value = 'chat_completions';
  apiType.fire('change');
  assert.equal(JSON.parse(body.value).temperature, 0.2);
  modelId.value = 'current-model';
  editor.get('pict-ai-reset-request-body').fire('click');
  assert.equal(JSON.parse(body.value).model, 'current-model');
  assert.equal(JSON.parse(body.value).temperature, undefined);
});

test('the request editor fits its content on opening, editing and resetting', () => {
  const editor = openEditor({modelSettings: true});
  const body = editor.get('pict-ai-model-settings').elements.request_body;
  body.clientWidth = 0;
  body.value = Array(30).fill('  "test": false').join('\n');
  body.clientWidth = 200;
  editor.get('request-body-details').fire('toggle');
  assert.equal(body.style.height, '546px');

  body.value += '\n}';
  body.fire('input');
  assert.equal(body.style.height, '564px');
  editor.get('pict-ai-reset-request-body').fire('click');
  const resetHeight = body.value.split('\n').length * 18 + 6;
  assert.equal(body.style.height, resetHeight + 'px');
});
