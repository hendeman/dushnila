const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(
  path.resolve(__dirname, '../../skinali/pict/static/skinali/js/admin-pict-import.js'), 'utf8',
);

class Element {
  constructor(value = '') {
    this.value = value;
    this.children = [];
    this.files = [];
    this.listeners = new Map();
  }

  addEventListener(type, listener) { this.listeners.set(type, listener); }
  dispatchEvent(event) { return this.listeners.get(event.type)?.(event); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  add(item) { this.append(item); }
  focus() {}
  setAttribute() {}
  closest(selector) { return this.parents?.[selector]; }
}

function makeFile(name, data, folder = 'серия') {
  return {
    name, size: 12, lastModified: 1, webkitRelativePath: folder + '/' + name,
    text: async () => JSON.stringify(data),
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
    _import_tag_token: new Element(),
    _import_photo_name: new Element(options.photoName || ''),
    csrfmiddlewaretoken: new Element('csrf'),
  };
  panel.parents = {form};
  panel.dataset = {enabled: 'true', photoEnabled: 'true', prepareUrl: '/prepare-import/'};
  importElement('labels').textContent = '{"alt":"Описание","photo":"Изображение","tags":"Теги"}';
  importElement('new-tags').textContent = '[]';
  photo.parents = {'.form-row': new Element()};
  alt.value = options.alt || '';
  const cache = {
    id_tags_from: [{value: '1', text: 'Найденный тег'}],
    id_tags_to: [{value: '2', text: 'Ручной выбор'}],
  };
  Object.defineProperty(tags, 'chosenOptions', {get: () => cache.id_tags_to});
  vm.runInNewContext(source, {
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
  });
  await new Promise(setImmediate);
  const change = (element) => element.dispatchEvent(new Event('change'));
  return {
    alt, tags, photo, confirmCalls, form, importElement, requests,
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
  const [firstTag, separator, lastTag] = nextForm.importElement('pending-names').children;
  assert.equal(firstTag.className, 'pict-import-pending-tag');
  assert.equal(firstTag.textContent, 'ветка');
  assert.equal(lastTag.className, 'pict-import-pending-tag');
  assert.equal(lastTag.textContent, 'цветы');
  assert.equal(separator, ', ');
  assert.match(nextForm.confirmCalls[0], /Теги/);
  assert.doesNotMatch(nextForm.confirmCalls[0], /Описание|Изображение/);
  nextForm.importElement('remove-tags').dispatchEvent(new Event('click'));
  assert.equal(nextForm.importElement('pending').hidden, true);
  assert.equal(nextForm.form.elements._import_tag_token.value, '');
  await nextForm.importElement('close-series').dispatchEvent(new Event('click'));
  assert.equal(nextForm.importElement('open').hidden, false);
  assert.equal(nextForm.importElement('file-choice').hidden, true);
  assert.equal(nextForm.importElement('folder-label').hidden, true);
  assert.equal(nextForm.importElement('folder-help').hidden, true);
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
