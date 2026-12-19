const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(
  path.resolve(__dirname, '../../skinali/pict/static/skinali/js/admin-pict-json-import.js'), 'utf8',
);
const choicesSource = fs.readFileSync(
  path.resolve(__dirname, '../../skinali/pict/static/skinali/js/admin-ai-field-choices.js'), 'utf8',
);

class Element {
  constructor(value = '') {
    this.value = value;
    this.children = [];
    this.files = [];
    this.listeners = new Map();
  }

  addEventListener(type, listener) {
    this.listeners.set(type, [...(this.listeners.get(type) || []), listener]);
  }
  dispatchEvent(event) { return this.listeners.get(event.type)?.map((handler) => handler(event)).at(-1); }
  before() {}
  append(...items) {
    this.children.push(...items);
    items.forEach((item) => { item.parentNode = this; });
  }
  get lastElementChild() { return this.children.at(-1); }
  querySelector(selector) { return selector === 'button' ? this.children[1] : null; }
  replaceChildren(...items) { this.children = items; }
  add(item) { this.append(item); }
  focus() {}
  setAttribute(name, value) { this[name] = value; }
  removeAttribute(name) { delete this[name]; }
  contains(item) { return this === item || this.children.includes(item); }
  getBoundingClientRect() { return this.rect ?? {top: 300, bottom: 332, left: 484, width: 32}; }
  closest(selector) { return this.parents?.[selector]; }
}

function makeFile(name, data, folder = 'серия') {
  return {
    name, size: 12, lastModified: 1, webkitRelativePath: folder + '/' + name,
    text: async () => JSON.stringify(data),
  };
}

function initializeChoices(context, options) {
  const {document, window} = context;
  const get = document.getElementById;
  get('pict-ai-import').dataset = {bound: String(Boolean(options.bound))};
  get('pict-json-import').dataset.scope = options.scope || 'admin:1';
  document.body = new Element();
  document.body.classList = {contains: () => false};
  document.documentElement = {clientWidth: 1000, clientHeight: 700};
  if (options.saved) {
    document.getElementById = (id) => id === 'pict-ai-import' ? null : get(id);
  }
  const events = new Element();
  document.addEventListener = window.addEventListener = events.addEventListener.bind(events);
  context.performance = {getEntriesByType: () => [{type: options.reload ? 'reload' : 'navigate'}]};
  context.sessionStorage = {
    getItem: (key) => options.drafts.get(key) ?? null,
    setItem: (key, value) => options.drafts.set(key, value),
    removeItem: (key) => options.drafts.delete(key),
  };
  vm.runInNewContext(choicesSource, context);
  events.dispatchEvent(new Event('DOMContentLoaded'));
  const tooltip = document.body.children[0];
  if (tooltip) {
    tooltip.style = {setProperty(name, value) { this[name] = value; }};
    tooltip.classList = {toggle(name, value) { tooltip[name] = value; }};
    tooltip.offsetWidth = 300;
    tooltip.offsetHeight = 90;
    tooltip.children[0].style = {};
  }
  const group = (field) => get('id_' + field).parentNode?.children[1];
  return {
    tooltip, events,
    previews(field) {
      return this.choices(field).map((button) => {
        button.dispatchEvent({type: 'pointerenter', pointerType: 'mouse'});
        const preview = tooltip.hidden ? null : tooltip.children[0].textContent;
        button.dispatchEvent({type: 'pointerleave', relatedTarget: null});
        return preview;
      });
    },
    field: (name) => get('id_' + name),
    generate: (values, selected = []) => window.pictApplyAIProposal({values, errors: {}, new_tags: []}, selected),
    choices: (field) => group(field)?.hidden ? [] : group(field)?.children.filter((b) => !b.hidden) ?? [],
    pick(field, label) {
      const target = this.choices(field).find((button) => button.textContent === label);
      assert.ok(target, 'Missing button ' + label + ' for ' + field);
      group(field).dispatchEvent({type: 'click', target});
    },
    leave: () => events.dispatchEvent(new Event('pagehide')),
    back: () => events.dispatchEvent({type: 'pageshow', persisted: true}),
  };
}

async function openForm(storage, proposal, options = {}) {
  const ids = new Map();
  const byId = (id) => {
    if (!ids.has(id)) {
      const element = new Element();
      element.id = id;
      ids.set(id, element);
    }
    return ids.get(id);
  };
  const importElement = (id) => byId('pict-import-' + id);
  const form = byId('form');
  const panel = byId('pict-json-import');
  const photo = byId('id_photo');
  const alt = byId('id_alt');
  const tags = byId('id_tags_to');
  const confirmCalls = [];
  const requests = [];
  const statusClasses = new Map();
  importElement('status').classList = {
    toggle: (name, value) => statusClasses.set(name, value),
    contains: (name) => statusClasses.get(name) ?? false,
  };
  form.querySelectorAll = () => [];
  form.elements = {
    _import_tag_token: new Element(options.token || ''),
    _import_selected_tags: new Element(JSON.stringify(options.newTags || [])),
    _import_photo_name: new Element(options.photoName || ''),
    csrfmiddlewaretoken: new Element('csrf'),
  };
  panel.parents = {form};
  panel.dataset = {enabled: 'true', photoEnabled: 'true', prepareUrl: '/prepare-import/'};
  importElement('labels').textContent = '{"alt":"Описание","photo":"Изображение","tags":"Теги"}';
  photo.parents = {'.form-row': new Element()};
  alt.value = options.alt || '';
  const cache = {
    id_tags_from: [{value: '1', text: 'Найденный тег'}],
    id_tags_to: [{value: '2', text: 'Ручной выбор'}],
  };
  Object.defineProperty(tags, 'chosenOptions', {get: () => cache.id_tags_to});
  const context = {
    document: {getElementById: byId, createElement: () => new Element()},
    window: {
      pictImportSeries: {forScope: () => storage},
      SelectBox: {cache},
      SelectFilter: {refresh_filtered_selects() {}, refresh_icons() {}, refresh_filtered_warning() {}},
      confirm(message) {
        confirmCalls.push(message);
        return options.confirm;
      },
    },
    fetch: async (url, request) => {
      assert.equal(url, '/prepare-import/');
      assert.equal(request.headers['X-CSRFToken'], 'csrf');
      requests.push(request);
      return {ok: options.ok ?? true, json: async () => proposal};
    },
    DataTransfer: class {
      files = [];
      items = {add: (file) => this.files.push(file)};
    },
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    Event,
  };
  vm.runInNewContext(source, context);
  await new Promise(setImmediate);
  const change = (element) => element.dispatchEvent(new Event('change'));
  return {
    ...(options.drafts && initializeChoices(context, options)),
    alt, tags, photo, confirmCalls, form, importElement, requests, apply: context.window.pictApplyImportProposal,
    description: byId('id_seo_description'),
    async selectFolder(files) {
      const directory = importElement('directory');
      directory.files = files;
      await change(directory);
    },
    async selectJson(name) {
      const files = importElement('files');
      files.value = name;
      await change(files);
    },
  };
}

test('new add form resumes the folder and matches the named photo', async () => {
  let saved;
  const storage = {
    restore: async () => saved,
    save: async (series) => { saved = series; },
    clear: async () => { saved = null; },
  };
  const photo = makeFile('sakura.jpg');
  const firstForm = await openForm(storage, {});
  assert.equal(firstForm.importElement('open').hidden, false);
  assert.equal(firstForm.importElement('folder-label').hidden, true);
  assert.equal(firstForm.importElement('folder-help').hidden, true);
  await firstForm.selectFolder([
    makeFile('901.json', {photo: photo.name}),
    makeFile('902.json', {}),
    photo,
    makeFile('unrelated.jpg'),
  ]);
  assert.equal(saved.photos.length, 1);
  assert.equal(saved.photos[0], photo);
  assert.equal(firstForm.importElement('open').hidden, true);
  const nextForm = await openForm(storage, {
    values: {alt: 'Сакура', photo: photo.name, tags: [1]},
    errors: {}, new_tags: ['ветка', 'цветы'], tag_token: 'signed',
  }, {confirm: true});
  assert.equal(nextForm.importElement('file-choice').hidden, false);
  assert.equal(nextForm.importElement('open').hidden, true);
  assert.equal(nextForm.importElement('folder-label').hidden, false);
  assert.equal(nextForm.importElement('folder-name').textContent, 'серия');
  assert.equal(nextForm.importElement('folder-help').hidden, false);
  await nextForm.selectJson('901.json');
  assert.equal(nextForm.alt.value, 'Сакура');
  assert.equal(nextForm.photo.files[0], photo);
  assert.equal(nextForm.form.elements._import_photo_name.value, photo.name);
  assert.equal(nextForm.tags.chosenOptions[0].value, '1');
  assert.equal(nextForm.form.elements._import_tag_token.value, 'signed');
  const [firstTag, lastTag] = nextForm.importElement('pending-names').children;
  assert.equal(firstTag.className, 'pict-import-pending-tag');
  assert.equal(firstTag.children[0].textContent, 'ветка');
  assert.equal(lastTag.className, 'pict-import-pending-tag');
  assert.equal(lastTag.children[0].textContent, 'цветы');
  assert.equal(lastTag.children[1].type, 'button');
  assert.match(lastTag.children[1]['aria-label'], /цветы/);
  lastTag.children[1].dispatchEvent(new Event('click'));
  assert.deepEqual(JSON.parse(nextForm.form.elements._import_selected_tags.value), ['ветка']);
  assert.equal(nextForm.tags.chosenOptions[0].value, '1');
  assert.equal(nextForm.form.elements._import_tag_token.value, 'signed');
  assert.match(nextForm.confirmCalls[0], /Теги/);
  assert.doesNotMatch(nextForm.confirmCalls[0], /Описание|Изображение/);
  nextForm.importElement('remove-tags').dispatchEvent(new Event('click'));
  assert.equal(nextForm.importElement('pending').hidden, true);
  assert.equal(nextForm.form.elements._import_tag_token.value, '');
  assert.equal(nextForm.form.elements._import_selected_tags.value, '[]');
  await nextForm.importElement('close-series').dispatchEvent(new Event('click'));
  assert.equal(nextForm.importElement('open').hidden, false);
  assert.equal(nextForm.importElement('file-choice').hidden, true);
  assert.equal(nextForm.importElement('folder-label').hidden, true);
  assert.equal(nextForm.importElement('folder-help').hidden, true);
});

test('individual removals survive other field imports and clear the token after the last tag', async () => {
  const file = makeFile('901.json');
  const storage = {restore: async () => ({folder: 'серия', json: [file], photos: []})};
  const editor = await openForm(storage, {values: {alt: 'Лимон'}, errors: {}, new_tags: []}, {
    newTags: ['лимон', 'вода', 'фрукт'], token: 'signed',
  });
  const names = editor.importElement('pending-names');
  const remove = (index) => names.children[index].children[1].dispatchEvent(new Event('click'));
  remove(1);
  await editor.selectJson(file.name);
  assert.equal(editor.alt.value, 'Лимон');
  assert.deepEqual(JSON.parse(editor.form.elements._import_selected_tags.value), ['лимон', 'фрукт']);
  assert.equal(editor.form.elements._import_tag_token.value, 'signed');
  remove(0);
  remove(0);
  assert.equal(editor.importElement('pending').hidden, true);
  assert.equal(editor.form.elements._import_tag_token.value, '');
  assert.equal(editor.form.elements._import_selected_tags.value, '[]');
  assert.equal(editor.tags.chosenOptions[0].value, '2');
});

test('selective AI regeneration keeps unselected fields and pending tags even with extra response keys', async () => {
  const editor = await openForm({}, {}, {newTags: ['Лимон'], token: 'signed', confirm: true});
  const count = editor.apply({
    values: {alt: 'Цитрусы', tags: [1], photo: 'other.jpg'}, errors: {photo: 'Нет фото'},
    new_tags: ['Апельсин'], tag_token: 'other',
  }, ['alt']);
  assert.equal(count, 1);
  assert.equal(editor.alt.value, 'Цитрусы');
  assert.equal(editor.tags.chosenOptions[0].value, '2');
  assert.equal(editor.form.elements._import_tag_token.value, 'signed');
  assert.equal(editor.form.elements._import_selected_tags.value, '["Лимон"]');
  assert.equal(editor.confirmCalls.length, 0);
  assert.equal(editor.photo.parents['.form-row'].children.length, 0);
});

test('AI choices preserve the initial text and the latest manual edit independently for five fields', async () => {
  const editor = await openForm({}, {}, {drafts: new Map(), confirm: true, alt: 'Моя подпись'});
  const fields = ['alt', 'page_description', 'seo_h1', 'seo_title', 'seo_description'];
  const values = (n) => Object.fromEntries(fields.map((field) => [field, field + ' ' + n]));
  const titles = (field) => editor.previews(field);
  const selected = (field) => editor.choices(field).filter((b) => b['aria-pressed'] === 'true').map((b) => b.textContent);
  const events = [];
  for (const type of ['input', 'change']) {
    editor.description.addEventListener(type, () => events.push(type));
  }
  editor.generate({...values(1), name: 901, tags: [1], is_popular: true});
  assert.deepEqual(titles('alt'), [null, 'Моя подпись']);
  assert.deepEqual(titles('seo_title'), []);
  editor.generate({...values(2), name: 902, is_popular: false});
  for (const field of fields) {
    assert.deepEqual(selected(field), ['2']);
    assert.deepEqual(editor.choices(field).filter((b) => b.disabled).map((b) => b.textContent), ['2']);
    assert.equal(editor.choices(field)[0].type, 'button');
    assert.equal(editor.choices(field)[0]['aria-controls'], 'id_' + field);
  }
  for (const field of ['name', 'tags', 'is_popular', 'photo', 'color', 'cat']) {
    assert.deepEqual(titles(field), []);
  }
  events.length = 0;
  editor.pick('seo_description', '1');
  assert.equal(editor.description.value, 'seo_description 1');
  assert.deepEqual(events, ['input', 'change']);
  editor.pick('alt', 'Мой текст');
  assert.equal(editor.alt.value, 'Моя подпись');
  editor.alt.value = 'Исправленная подпись';
  editor.alt.dispatchEvent(new Event('input'));
  editor.pick('alt', '2');
  editor.pick('alt', 'Мой текст');
  assert.equal(editor.alt.value, 'Исправленная подпись');
  assert.deepEqual(selected('alt'), ['Мой текст']);
  assert.deepEqual(titles('alt'), ['alt 1', 'alt 2', null]);
  assert.equal(editor.field('seo_title').value, 'seo_title 2');
  assert.equal(editor.confirmCalls.length, 2);
  assert.equal(editor.requests.length, 0);
});

test('selective AI responses skip duplicates, cancellations and extra fields, JSON adds no numbered choices', async () => {
  const options = {drafts: new Map(), confirm: true};
  const editor = await openForm({}, {}, options);
  editor.apply({values: {alt: 'Из JSON'}, errors: {}});
  assert.deepEqual(editor.choices('alt'), []);
  editor.generate({alt: 'Один', seo_title: 'Заголовок'});
  editor.generate({alt: 'Два', seo_title: 'Лишнее'}, ['alt']);
  editor.generate({alt: 'Два'});
  editor.generate({alt: 'Один'});
  options.confirm = false;
  assert.equal(editor.generate({alt: 'Отменён'}), null);
  assert.deepEqual(editor.previews('alt'), [null, 'Два', 'Из JSON']);
  assert.equal(editor.choices('alt')[0]['aria-pressed'], 'true');
  assert.deepEqual(editor.choices('seo_title'), []);
  assert.equal(editor.field('seo_title').value, 'Заголовок');
});

test('a first manual edit after generation remains available and an empty field can restore its AI text', async () => {
  const editor = await openForm({}, {}, {drafts: new Map(), confirm: true});
  editor.generate({seo_description: 'Первый ответ'});
  editor.description.value = '';
  editor.description.dispatchEvent(new Event('input'));
  editor.pick('seo_description', '1');
  assert.equal(editor.description.value, 'Первый ответ');
  editor.description.value = 'Мой вариант';
  editor.description.dispatchEvent(new Event('input'));
  editor.generate({seo_description: 'Второй ответ'});
  editor.pick('seo_description', 'Мой текст');
  assert.equal(editor.description.value, 'Мой вариант');
  assert.deepEqual(editor.previews('seo_description'), ['Первый ответ', 'Второй ответ', null]);
});

test('reattaching the same file retains choices, a different photo cannot reuse an old AI result as manual', async () => {
  const editor = await openForm({}, {}, {drafts: new Map(), confirm: true, alt: 'Исходный текст'});
  const attach = (modified) => {
    editor.photo.files = [{...makeFile('photo.jpg'), lastModified: modified}];
    editor.photo.dispatchEvent(new Event('change'));
  };
  attach(1);
  editor.generate({alt: 'Лимон'});
  attach(1);
  assert.equal(editor.choices('alt').length, 2);
  attach(2);
  assert.deepEqual(editor.choices('alt'), []);
  editor.generate({alt: 'Вишня'});
  editor.generate({alt: 'Яблоко'});
  assert.deepEqual(editor.previews('alt'), ['Вишня', null]);
});

test('the selected AI or manual choice is disabled, closes its preview and ignores repeated clicks', async () => {
  const editor = await openForm({}, {}, {drafts: new Map(), confirm: true, alt: 'Моя подпись'});
  editor.generate({alt: 'Текст ИИ'});
  const [version, manual] = editor.choices('alt');
  let changes = 0;
  editor.alt.addEventListener('change', () => { changes++; });
  assert.equal(version.disabled, true);
  assert.equal(manual.disabled, false);
  editor.pick('alt', '1');
  assert.equal(changes, 0);
  manual.dispatchEvent({type: 'pointerenter', pointerType: 'mouse'});
  assert.equal(editor.tooltip.hidden, false);
  editor.pick('alt', 'Мой текст');
  assert.equal(editor.tooltip.hidden, true);
  assert.equal(manual['aria-describedby'], undefined);
  assert.equal(manual.disabled, true);
  assert.equal(version.disabled, false);
  assert.deepEqual(editor.previews('alt'), ['Текст ИИ', null]);
  editor.pick('alt', 'Мой текст');
  assert.equal(changes, 1);
  editor.pick('alt', '1');
  assert.equal(changes, 2);
  assert.deepEqual(editor.previews('alt'), [null, 'Моя подпись']);
  editor.alt.value = 'Новая правка';
  editor.alt.dispatchEvent(new Event('input'));
  assert.equal(manual.disabled, true);
  assert.equal(version.disabled, false);
});

test('version tooltips sit above the button, stay inside the viewport and support keyboard focus', async () => {
  const editor = await openForm({}, {}, {drafts: new Map(), confirm: true, alt: 'Моя подпись'});
  const {tooltip, events} = editor;
  const text = tooltip.children[0];
  editor.generate({alt: '<b>Ответ ИИ</b>'});
  editor.generate({alt: 'Второй ответ'});
  const [version, , manual] = editor.choices('alt');
  assert.equal(version.title, undefined);
  assert.equal(tooltip.hidden, true);
  version.dispatchEvent({type: 'pointerenter', pointerType: 'mouse'});
  assert.equal(tooltip.hidden, false);
  assert.equal(tooltip.role, 'tooltip');
  assert.equal(text.textContent, '<b>Ответ ИИ</b>');
  assert.equal(tooltip.style.top, '210px');
  assert.equal(tooltip.style.left, '350px');
  assert.equal(tooltip.style['--arrow-x'], '150px');
  assert.equal(tooltip.below, false);
  assert.equal(version['aria-describedby'], tooltip.id);
  version.dispatchEvent({type: 'pointerleave', relatedTarget: text});
  events.dispatchEvent({type: 'scroll', target: text});
  assert.equal(tooltip.hidden, false);
  tooltip.dispatchEvent({type: 'pointerleave', relatedTarget: null});
  assert.equal(tooltip.hidden, true);
  assert.equal(version['aria-describedby'], undefined);

  manual.rect = {top: 40, bottom: 72, left: 900, width: 80};
  manual.matches = (selector) => selector === ':focus-visible';
  manual.dispatchEvent(new Event('focus'));
  assert.equal(text.textContent, 'Моя подпись');
  assert.equal(tooltip.style.top, '72px');
  assert.equal(tooltip.style.left, '692px');
  assert.equal(tooltip.style['--arrow-x'], '248px');
  assert.equal(tooltip.below, true);
  events.dispatchEvent({type: 'keydown', key: 'Escape'});
  assert.equal(tooltip.hidden, true);
  assert.equal(editor.alt.value, 'Второй ответ');
  manual.dispatchEvent(new Event('focus'));
  manual.dispatchEvent(new Event('blur'));
  assert.equal(tooltip.hidden, true);
  version.dispatchEvent({type: 'pointerenter', pointerType: 'mouse'});
  editor.generate({alt: 'Другой ответ'});
  assert.equal(tooltip.hidden, true);
});

test('temporary choices survive reload and invalid POST and disappear after successful save or a fresh add form', async () => {
  const drafts = new Map();
  const open = (options = {}) => openForm({}, {}, {drafts, confirm: true, ...options});
  const editor = await open({alt: 'Мой лимон'});
  editor.generate({alt: 'Лимон'});
  editor.generate({alt: 'Половинки лимона'});
  editor.pick('alt', '1');
  editor.leave();
  const reload = await open({reload: true});
  assert.equal(reload.alt.value, 'Лимон');
  reload.leave();
  const bound = await open({bound: true, alt: 'Лимон'});
  bound.pick('alt', 'Мой текст');
  assert.equal(bound.alt.value, 'Мой лимон');
  bound.leave();
  assert.equal(drafts.size, 1);
  await open({saved: true});
  assert.equal(drafts.size, 0);
  bound.back();
  assert.deepEqual(bound.choices('alt'), []);
  editor.leave();
  const next = await open();
  assert.deepEqual(next.choices('alt'), []);
  assert.equal(next.alt.value, '');
  assert.equal(drafts.size, 0);
  editor.leave();
  const other = await open({scope: 'admin:2', reload: true});
  assert.deepEqual(other.choices('alt'), []);
  assert.equal(other.alt.value, '');
});

test('importing Meta description fills the textarea, opens SEO and notifies the character counter', async () => {
  const {description, apply} = await openForm({}, {});
  const details = {open: false};
  description.type = 'textarea';
  description.parents = {details};
  const events = [];
  for (const type of ['input', 'change']) {
    description.addEventListener(type, () => events.push(type));
  }
  const text = 'Лимонные дольки и отражения на воде.';
  assert.equal(apply({values: {seo_description: text}, errors: {}}), 1);
  assert.equal(description.value, text);
  assert.equal(details.open, true);
  assert.deepEqual(events, ['input', 'change']);
});

test('a missing photo is reported beside the field and the valid values still apply', async () => {
  const file = makeFile('901.json', {alt: 'Сакура', photo: 'sakura.jpg'});
  const storage = {restore: async () => ({folder: 'серия', json: [file], photos: []})};
  const editor = await openForm(storage, {
    values: {alt: 'Сакура', photo: 'sakura.jpg'}, errors: {}, new_tags: [],
  });
  await editor.selectJson(file.name);
  assert.equal(editor.alt.value, 'Сакура');
  assert.equal(editor.confirmCalls.length, 0);
  assert.match(editor.photo.parents['.form-row'].children[0].textContent, /sakura.jpg/);
  assert.match(editor.importElement('status').textContent, /Подставлено значений: 1/);
  assert.equal(editor.importElement('status').classList.contains('pict-import-status-error'), false);
});

test('cancel leaves existing fields and their choices intact', async () => {
  const file = makeFile('901.json', {alt: 'Сакура', tags: ['другой']});
  const storage = {restore: async () => ({folder: 'серия', json: [file], photos: []})};
  const editor = await openForm(storage, {
    values: {alt: 'Сакура', tags: [1]}, errors: {}, new_tags: [],
  }, {alt: 'Вручную', confirm: false});
  await editor.selectJson(file.name);
  assert.equal(editor.alt.value, 'Вручную');
  assert.equal(editor.tags.chosenOptions[0].value, '2');
  assert.match(editor.confirmCalls[0], /Описание, Теги/);
});

test('import sends the original file and displays the server syntax error', async () => {
  const file = makeFile('901.json');
  const storage = {restore: async () => ({folder: 'серия', json: [file], photos: []})};
  const error = 'Ошибка JSON, строка 10, столбец 12. Удалите запятую после последнего элемента.';
  const editor = await openForm(storage, {error}, {alt: 'Вручную', ok: false});
  await editor.selectJson(file.name);
  assert.equal(editor.requests[0].body, file);
  assert.equal(editor.importElement('status').textContent, error);
  assert.equal(editor.importElement('status').classList.contains('pict-import-status-error'), true);
  assert.equal(editor.alt.value, 'Вручную');
});
