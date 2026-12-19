(() => {
  'use strict';

  const panel = document.getElementById('pict-json-import');
  const form = panel.closest('form');
  const labels = JSON.parse(document.getElementById('pict-import-labels').textContent);
  const fileInput = document.getElementById('pict-import-json-file');
  const directory = document.getElementById('pict-import-directory');
  const choice = document.getElementById('pict-import-file-choice');
  const jsonFiles = document.getElementById('pict-import-files');
  const status = document.getElementById('pict-import-status');
  const openImport = document.getElementById('pict-import-open');
  const changeFolder = document.getElementById('pict-import-change-folder');
  const closeSeries = document.getElementById('pict-import-close-series');
  const folderLabel = document.getElementById('pict-import-folder-label');
  const folderHelp = document.getElementById('pict-import-folder-help');
  const folderName = document.getElementById('pict-import-folder-name');
  const pending = document.getElementById('pict-import-pending');
  const pendingNames = document.getElementById('pict-import-pending-names');
  const tagToken = form.elements._import_tag_token;
  const selectedTags = form.elements._import_selected_tags;
  const photoName = form.elements._import_photo_name;
  const storage = window.pictImportSeries?.forScope(panel.dataset.scope);
  const photoEnabled = panel.dataset.photoEnabled === 'true';
  const photo = document.getElementById('id_photo');
  const relationFields = new Set(['color', 'cat', 'tags']);
  let newTags = JSON.parse(selectedTags.value);
  let series = null;
  let busy = false;
  let storageWarning = '';

  function showStatus(message, isError = false) {
    status.hidden = !message;
    status.classList.toggle('pict-import-status-error', isError);
    status.textContent = message;
  }

  function showPending() {
    selectedTags.value = JSON.stringify(newTags);
    if (!newTags.length) {
      tagToken.value = '';
    }
    pending.hidden = !newTags.length;
    pendingNames.replaceChildren();
    newTags.forEach((name, index) => {
      const tag = document.createElement('span');
      tag.className = 'pict-import-pending-tag';
      const label = document.createElement('span');
      label.textContent = name;
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = '×';
      remove.setAttribute('aria-label', 'Не добавлять тег «' + name + '»');
      remove.addEventListener('click', () => {
        newTags.splice(index, 1);
        showPending();
        const next = pendingNames.children[index] || pendingNames.lastElementChild;
        const focusTarget = next ? next.querySelector('button') : (series ? changeFolder : openImport);
        focusTarget.focus({preventScroll: true});
      });
      tag.append(label, remove);
      pendingNames.append(tag);
    });
  }

  function updateChoice() {
    openImport.hidden = Boolean(series);
    choice.hidden = !series;
    changeFolder.hidden = !series;
    closeSeries.hidden = !series;
    folderLabel.hidden = !series;
    folderHelp.hidden = !series;
    folderName.textContent = series?.folder || '';
    jsonFiles.replaceChildren(new Option('Выберите файл', ''));
    if (series) {
      const names = series.json.map((file) => file.name).sort((a, b) => a.localeCompare(b, 'ru', {numeric: true}));
      for (const name of names) {
        jsonFiles.add(new Option(name, name));
      }
    }
  }

  function messageAt(field, text) {
    const element = field?.closest('.form-row');
    if (!element) {
      return;
    }
    const error = document.createElement('p');
    error.className = 'errornote pict-import-field-error';
    error.setAttribute('role', 'status');
    error.textContent = text;
    element.append(error);
    // Уведомление должно быть видно и в свёрнутом блоке SEO.
    const details = element.closest('details');
    if (details) {
      details.open = true;
    }
  }

  function attachPhoto(file) {
    const transfer = new DataTransfer();
    transfer.items.add(file);
    photo.files = transfer.files;
    photo.dispatchEvent(new Event('change', {bubbles: true}));
    photoName.value = file.name;
  }

  function choiceLists(field) {
    const baseId = 'id_' + field;
    const from = document.getElementById(baseId + '_from');
    const to = document.getElementById(baseId + '_to');
    const select = document.getElementById(baseId);
    if (from && to && window.SelectBox?.cache[to.id]) {
      return {
        selected: window.SelectBox.cache[to.id].map((option) => option.value),
        available: [...window.SelectBox.cache[from.id], ...window.SelectBox.cache[to.id]],
        element: to,
        write(wanted) {
          window.SelectBox.cache[from.id] = this.available.filter((option) => !wanted.has(option.value));
          window.SelectBox.cache[to.id] = this.available.filter((option) => wanted.has(option.value));
          window.SelectFilter.refresh_filtered_selects(baseId);
          window.SelectFilter.refresh_icons(baseId);
          window.SelectFilter.refresh_filtered_warning(baseId);
        },
      };
    }
    return {
      selected: Array.from(select.selectedOptions, (option) => option.value),
      available: Array.from(select.options),
      element: select,
      write(wanted) {
        for (const option of select.options) {
          option.selected = wanted.has(option.value);
        }
      },
    };
  }

  function relationChange(field, ids, proposal) {
    const lists = choiceLists(field);
    const available = new Set(lists.available.map((option) => option.value));
    const wanted = new Set(ids.map(String).filter((id) => available.has(id)));
    const pendingTags = field === 'tags' ? proposal.new_tags : [];
    if (!wanted.size && !pendingTags.length) {
      return null;
    }
    const tagListChanged = field === 'tags' && (
      pendingTags.length !== newTags.length || newTags.some((tag) => !pendingTags.includes(tag))
    );
    const changed = tagListChanged || wanted.size !== lists.selected.length || lists.selected.some((id) => !wanted.has(id));
    if (!changed) {
      return null;
    }
    return {
      field,
      count: wanted.size,
      overwrites: !!lists.selected.length || field === 'tags' && !!newTags.length,
      apply() {
        lists.write(wanted);
        if (field === 'tags') {
          newTags = [...pendingTags];
          tagToken.value = proposal.tag_token;
          showPending();
        }
      },
    };
  }

  function scalarChange(field, value) {
    const input = document.getElementById('id_' + field);
    if (field === 'photo') {
      const file = series?.photos.find((item) => item.name === value);
      if (!file?.size) {
        messageAt(input, 'Файл «' + value + '» отсутствует в выбранной папке или пуст.');
        return null;
      }
      if (input.files[0]?.name === file.name && input.files[0].size === file.size &&
          input.files[0].lastModified === file.lastModified) {
        return null;
      }
      return {field, count: 1, overwrites: !!input.files.length, apply: () => attachPhoto(file)};
    }
    const checkbox = input.type === 'checkbox';
    const current = checkbox ? input.checked : input.value;
    const next = checkbox ? value : String(value);
    if (current === next) {
      return null;
    }
    return {
      field,
      count: 1,
      overwrites: checkbox || current.trim() !== '',
      apply() {
        if (checkbox) {
          input.checked = next;
        } else {
          input.value = next;
        }
        const details = input.closest('details');
        if (details) {
          details.open = true;
        }
        input.dispatchEvent(new Event('input', {bubbles: true}));
        input.dispatchEvent(new Event('change', {bubbles: true}));
      },
    };
  }

  function applyProposal(proposal, fields = []) {
    const included = (field) => !fields.length || fields.includes(field);
    for (const error of form.querySelectorAll('.pict-import-field-error')) {
      if (!fields.length || fields.some((field) => error.closest('.field-' + field))) {
        error.remove();
      }
    }
    for (const [field, text] of Object.entries(proposal.errors)) {
      if (!included(field)) {
        continue;
      }
      const element = relationFields.has(field) ? choiceLists(field).element : document.getElementById('id_' + field);
      messageAt(element, text);
    }
    const changes = Object.entries(proposal.values).filter(([field]) => included(field)).map(([field, value]) => (
      relationFields.has(field) ? relationChange(field, value, proposal) : scalarChange(field, value)
    )).filter(Boolean);
    const overwrites = changes.filter((change) => change.overwrites).map((change) => labels[change.field]);
    if (overwrites.length && !window.confirm('Заменить заполненные значения?\n\n' + overwrites.join(', '))) {
      return null;
    }
    let total = 0;
    for (const change of changes) {
      try {
        change.apply();
        total += change.count;
      } catch {
        const element = document.getElementById('id_' + change.field);
        messageAt(element, 'Не удалось подставить значение. Выберите его вручную.');
      }
    }
    return total;
  }

  window.pictApplyImportProposal = applyProposal;

  async function applyImport(file) {
    if (!file || busy) {
      return;
    }
    busy = true;
    jsonFiles.disabled = true;
    showStatus('Читаем ' + file.name + '…');
    form.querySelectorAll('.pict-import-field-error').forEach((error) => error.remove());
    try {
      const response = await fetch(panel.dataset.prepareUrl, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': form.elements.csrfmiddlewaretoken.value},
        body: file,
      });
      if (response.status === 413) {
        showStatus('Файл JSON слишком большой.', true);
        return;
      }
      const proposal = await response.json();
      if (!response.ok) {
        showStatus(proposal.error || 'Не удалось прочитать JSON.', true);
        return;
      }
      const total = applyProposal(proposal);
      if (total === null) {
        showStatus('Импорт отменён. Значения формы сохранены.');
        return;
      }
      showStatus(file.name + '. Подставлено значений: ' + total + '.' + storageWarning);
    } catch {
      showStatus('Не удалось подготовить импорт. Проверьте файл и попробуйте ещё раз.', true);
    } finally {
      busy = false;
      jsonFiles.disabled = false;
      jsonFiles.value = '';
    }
  }

  openImport.addEventListener('click', () => {
    if (busy) {
      return;
    }
    if (panel.dataset.enabled !== 'true') {
      showStatus('Выберите хотя бы одно поле в настройках импорта.');
      const link = document.createElement('a');
      link.href = panel.dataset.settingsUrl;
      link.textContent = 'Настройки импорта JSON';
      status.append(' ', link);
    } else if (!photoEnabled) {
      fileInput.click();
    } else {
      directory.click();
    }
  });
  changeFolder.addEventListener('click', () => {
    if (!busy) {
      directory.click();
    }
  });
  closeSeries.addEventListener('click', async () => {
    if (busy) {
      return;
    }
    series = null;
    photoName.value = '';
    storageWarning = '';
    updateChoice();
    openImport.focus();
    try {
      await storage.clear();
      showStatus('Серия завершена.');
    } catch {
      showStatus('Серия завершена в открытой форме.');
    }
  });
  fileInput.addEventListener('change', () => {
    const file = fileInput.files[0];
    fileInput.value = '';
    applyImport(file);
  });
  directory.addEventListener('change', async () => {
    const rootFiles = Array.from(directory.files).filter((file) => file.webkitRelativePath.split('/').length === 2);
    directory.value = '';
    const json = rootFiles.filter((file) => /\.json$/i.test(file.name));
    if (!json.length) {
      showStatus('В выбранной папке нет файлов JSON.', true);
      return;
    }
    busy = true;
    jsonFiles.disabled = true;
    // Сохраняем только фотографии, на которые ссылаются JSON этой папки.
    const names = new Set(await Promise.all(json.map(async (file) => {
      try {
        return JSON.parse(await file.text())?.photo;
      } catch {
        return null;
      }
    })));
    series = {
      folder: json[0].webkitRelativePath.split('/')[0],
      json,
      photos: rootFiles.filter((file) => names.has(file.name)),
    };
    photoName.value = '';
    storageWarning = '';
    showStatus('Подготавливаем серию импорта…');
    try {
      await storage.save(series);
    } catch {
      storageWarning = ' Папка доступна только в открытой форме. Браузер не смог сохранить серию.';
    }
    busy = false;
    jsonFiles.disabled = false;
    updateChoice();
    if (json.length === 1) {
      applyImport(json[0]);
    } else {
      showStatus('Выберите JSON из папки «' + series.folder + '».' + storageWarning);
      jsonFiles.focus();
    }
  });
  jsonFiles.addEventListener('change', () => applyImport(series?.json.find((file) => file.name === jsonFiles.value)));
  document.getElementById('pict-import-remove-tags').addEventListener('click', () => {
    newTags = [];
    showPending();
  });
  photo.addEventListener('change', () => { photoName.value = ''; });

  async function initialize() {
    showPending();
    if (photoEnabled) {
      try {
        series = await storage.restore();
      } catch {
        // При недоступном хранилище папку по-прежнему можно открыть в текущей форме.
      }
      if (photoName.value && !photo.files.length) {
        const file = series?.photos.find((item) => item.name === photoName.value);
        if (file) {
          try {
            attachPhoto(file);
          } catch {
            messageAt(photo, 'Не удалось восстановить изображение. Выберите его вручную.');
          }
        }
      }
    }
    updateChoice();
    panel.hidden = false;
  }

  initialize();
})();
