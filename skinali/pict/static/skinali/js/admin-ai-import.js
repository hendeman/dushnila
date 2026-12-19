(() => {
  'use strict';

  const element = (id) => document.getElementById('pict-ai-' + id);

  function showStatus(target, text, state) {
    target.hidden = !text;
    target.textContent = text;
    target.classList.toggle('pict-ai-error', state === 'error');
    target.classList.toggle('pict-ai-pending', state === 'pending');
  }

  async function request(url, {body, token, signal} = {}) {
    const response = await fetch(url, {
      method: body ? 'POST' : 'GET',
      headers: token ? {'X-CSRFToken': token} : {},
      body,
      signal,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || 'Запрос не выполнен. Обновите страницу и попробуйте ещё раз.');
      error.result = data;
      throw error;
    }
    return data;
  }

  function watchTextareaHeight(textarea) {
    const emptyRows = textarea.rows;
    textarea.style.overflowY = 'hidden';
    textarea.style.resize = 'none';

    const measure = textarea.cloneNode(false);
    measure.removeAttribute('id');
    measure.removeAttribute('name');
    measure.setAttribute('aria-hidden', 'true');
    Object.assign(measure.style, {
      position: 'fixed',
      inset: '0 auto auto 0',
      visibility: 'hidden',
      height: 'auto',
      maxWidth: 'none',
    });
    textarea.after(measure);

    function fitHeight() {
      const {width} = textarea.getBoundingClientRect();
      if (!width) {
        return;
      }
      measure.style.width = width + 'px';
      measure.value = textarea.value;
      measure.rows = measure.value.trim() ? 1 : emptyRows;
      const borders = measure.offsetHeight - measure.clientHeight;
      const height = (measure.scrollHeight + borders) + 'px';
      if (textarea.style.height !== height) {
        textarea.style.height = height;
      }
    }

    textarea.addEventListener('input', fitHeight);
    window.addEventListener('resize', fitHeight);
    fitHeight();
    return fitHeight;
  }

  function initializeDefaultModel(form) {
    const radios = Array.from(form.querySelectorAll('input[name="default_model"]'));
    const status = element('default-model-status');
    let saved = radios.find((radio) => radio.checked);

    form.addEventListener('change', async (event) => {
      const selected = event.target;
      if (!radios.includes(selected) || !selected.checked) {
        return;
      }

      const body = new FormData(form);
      showStatus(status, '');
      for (const radio of radios) {
        radio.disabled = true;
      }
      try {
        await request(form.action, {body});
        saved = selected;
        showStatus(status, 'Модель по умолчанию сохранена.');
      } catch (error) {
        for (const radio of radios) {
          radio.checked = radio === saved;
        }
        showStatus(status, error.message, 'error');
      } finally {
        for (const radio of radios) {
          radio.disabled = false;
        }
      }
    });
  }

  function showTestResult(result) {
    const info = result.diagnostics;
    element('diagnostics').hidden = !info;
    if (info) {
      element('http-status').textContent = info.http_status ?? '—';
      element('elapsed').textContent = info.elapsed_ms == null ? '—' :
        (info.elapsed_ms / 1000).toLocaleString('ru-RU', {minimumFractionDigits: 2, maximumFractionDigits: 3}) + ' с';
      element('input-tokens').textContent = info.input_tokens?.toLocaleString('ru-RU') ?? '—';
      element('output-tokens').textContent = info.output_tokens?.toLocaleString('ru-RU') ?? '—';
      element('finish-reason').textContent = info.finish_reason || '—';
      element('token-limit').hidden = !['length', 'MAX_TOKENS'].includes(info.finish_reason);
      element('json-valid').textContent = info.json_valid == null ? '—' : (info.json_valid ? 'Да' : 'Нет');
      element('accepted-fields').textContent = info.requested_fields && info.json_valid != null ?
        info.accepted_fields + ' из ' + info.requested_fields : '—';
    }

    const details = element('response-details');
    details.open = false;
    details.hidden = !info?.response_body;
    element('response-body').textContent = info?.response_body ?? '';
    element('model-answer').hidden = !result.raw;
    element('raw-answer').textContent = result.raw ?? '';
    const lines = [];
    if (result.values) {
      const accepted = Object.keys(result.values);
      lines.push(accepted.length ? 'Поля, прошедшие проверку — ' + accepted.join(', ') : 'Нет значений для подстановки.');
      for (const [field, error] of Object.entries(result.errors)) {
        lines.push(field + ' — ' + error);
      }
      if (result.new_tags.length) {
        lines.push('Предложены новые теги — ' + result.new_tags.join(', '));
      }
    } else {
      lines.push('Проверка полей прервана.');
    }
    element('test-validation').textContent = lines.join('\n');
    element('test-output').hidden = !info && !result.raw;
  }

  function initializeProxySettings() {
    const proxyDialog = element('proxy-dialog');
    const proxyForm = element('proxy-toggle');
    const proxyEnabled = proxyForm.elements.proxy_enabled;
    const proxyStatus = element('proxy-status');
    element('edit-proxy').addEventListener('click', () => proxyDialog.showModal());
    proxyDialog.querySelector('[data-close-dialog]').addEventListener('click', () => proxyDialog.close());
    if (proxyDialog.dataset.hasErrors === 'true') {
      proxyDialog.showModal();
    }

    proxyEnabled.addEventListener('change', async () => {
      const desired = proxyEnabled.checked;
      const body = new FormData(proxyForm);
      proxyEnabled.disabled = true;
      try {
        const result = await request(proxyForm.action, {body});
        proxyEnabled.checked = result.proxy_enabled;
        showStatus(proxyStatus, result.proxy_enabled ? 'Прокси включён.' : 'Прокси выключен.');
      } catch (error) {
        proxyEnabled.checked = !desired;
        showStatus(proxyStatus, error.message, 'error');
      } finally {
        proxyEnabled.disabled = false;
      }
    });
  }

  function initializeSettings(panel) {
    initializeDefaultModel(element('default-model-form'));
    initializeProxySettings();
    const contextForm = element('context-settings');
    watchTextareaHeight(contextForm.elements.context);
    const preview = element('context-preview');
    const previewStatus = element('preview-status');
    const previewButton = element('show-context');
    const showPreviewLabel = previewButton.value;
    const dialog = element('test-dialog');
    const testForm = element('test-form');
    const testStatus = element('test-status');
    const output = element('test-output');
    const testSubmit = testForm.querySelector('[type="submit"]');
    let testRequest = null;

    function setPreviewVisible(visible) {
      preview.hidden = !visible;
      previewButton.value = visible ? 'Скрыть полный контекст' : showPreviewLabel;
      previewButton.setAttribute('aria-expanded', String(visible));
    }

    previewButton.addEventListener('click', async () => {
      if (!preview.hidden) {
        setPreviewVisible(false);
        return;
      }

      const body = new FormData(contextForm);
      body.set('action', 'preview');
      previewButton.disabled = true;
      showStatus(previewStatus, '');
      try {
        const result = await request(panel.dataset.contextUrl, {body});
        preview.textContent = result.context;
        setPreviewVisible(true);
      } catch (error) {
        showStatus(previewStatus, error.message, 'error');
      } finally {
        previewButton.disabled = false;
      }
    });

    for (const button of panel.querySelectorAll('[data-test-model]')) {
      button.addEventListener('click', () => {
        testForm.reset();
        testForm.elements.model.value = button.dataset.testModel;
        element('test-title').textContent = 'Проверка модели «' + button.dataset.modelName + '»';
        showStatus(testStatus, '');
        output.hidden = true;
        dialog.showModal();
      });
    }
    dialog.querySelector('[data-close-dialog]').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => {
      testRequest?.abort();
      testRequest = null;
      testSubmit.disabled = false;
      testForm.reset();
      showStatus(testStatus, '');
    });

    testForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (testRequest) {
        return;
      }
      const controller = new AbortController();
      testRequest = controller;
      testSubmit.disabled = true;
      output.hidden = true;
      showStatus(testStatus, 'Отправляем изображение модели…', 'pending');
      try {
        const result = await request(panel.dataset.generateUrl, {
          body: new FormData(testForm), signal: controller.signal,
        });
        if (testRequest !== controller || !dialog.open) {
          return;
        }
        showTestResult(result);
        showStatus(testStatus, 'Ответ получен.');
      } catch (error) {
        if (testRequest === controller && dialog.open) {
          showStatus(testStatus, error.message, 'error');
          if (error.result) {
            showTestResult(error.result);
          }
        }
      } finally {
        if (testRequest === controller) {
          testRequest = null;
          testSubmit.disabled = false;
        }
      }
    });
  }

  function initializeFieldPicker(onGenerate) {
    const dialog = element('fields-dialog');
    const list = element('field-list');
    const all = element('all-fields');
    const submit = element('generate-selected');
    let choices = [];

    function selected() {
      return choices.filter((input) => input.checked).map((input) => input.value);
    }

    function update() {
      const count = selected().length;
      all.checked = count === choices.length;
      all.indeterminate = count > 0 && !all.checked;
      submit.disabled = count === 0;
    }

    all.addEventListener('change', () => {
      for (const input of choices) {
        input.checked = all.checked;
      }
      update();
    });
    list.addEventListener('change', update);
    dialog.querySelector('[data-close-dialog]').addEventListener('click', () => dialog.close());
    submit.addEventListener('click', () => {
      const fields = selected();
      if (fields.length && dialog.open) {
        dialog.close();
        onGenerate(fields);
      }
    });

    return (fields, lastSelection) => {
      list.replaceChildren();
      choices = Object.entries(fields).map(([key, title]) => {
        const label = document.createElement('label');
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.value = key;
        input.checked = lastSelection?.has(key) ?? true;
        label.append(input, ' ' + title);
        list.append(label);
        return input;
      });
      update();
      dialog.showModal();
    };
  }

  function initializeImport(panel) {
    const enabled = element('enabled');
    const controls = element('controls');
    const model = element('model');
    enabled.checked = false;
    panel.hidden = false;
    if (!model) {
      enabled.addEventListener('change', () => { controls.hidden = !enabled.checked; });
      return;
    }

    const upload = document.getElementById('id_photo');
    const regenerate = element('regenerate');
    const status = element('status');
    const dialog = element('context-dialog');
    const edit = element('edit-context');
    const save = element('save-context');
    const saveAndGenerate = element('save-regenerate');
    const contextText = element('context-text');
    const fitContextHeight = watchTextareaHeight(contextText);
    const contextStatus = element('context-status');
    const token = panel.closest('form').elements.csrfmiddlewaretoken.value;
    const showFields = initializeFieldPicker(generate);
    let generation = null;
    let lastSelection = null;

    function ready() {
      return enabled.checked && Boolean(model.value && upload.files[0]);
    }

    function refreshControls() {
      controls.hidden = !enabled.checked;
      regenerate.disabled = !ready() || Boolean(generation);
    }

    function cancelGeneration() {
      generation?.abort();
      generation = null;
      if (element('fields-dialog').open) {
        element('fields-dialog').close();
      }
      showStatus(status, '');
      refreshControls();
    }

    async function runImportRequest({url, body, message}, onResult) {
      if (!ready() || generation) {
        return;
      }
      const controller = new AbortController();
      generation = controller;
      refreshControls();
      showStatus(status, message, 'pending');
      try {
        const result = await request(url, {body, token, signal: controller.signal});
        if (generation === controller) {
          onResult(result);
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          showStatus(status, error.message, 'error');
        }
      } finally {
        if (generation === controller) {
          generation = null;
          refreshControls();
        }
      }
    }

    function chooseFields() {
      return runImportRequest({
        url: panel.dataset.contextUrl + '?fields=1', message: 'Загружаем список полей…',
      }, ({fields}) => {
        if (!Object.keys(fields).length) {
          showStatus(status, 'Нет доступных полей для ИИ. Проверьте настройки импорта JSON и общий контекст.', 'error');
          return;
        }
        showStatus(status, '');
        showFields(fields, lastSelection);
      });
    }

    function generate(fields = []) {
      const applyProposal = window.pictApplyAIProposal ?? window.pictApplyImportProposal;
      if (typeof applyProposal !== 'function') {
        showStatus(status, 'Автозаполнение не загрузилось. Обновите страницу и повторите попытку.', 'error');
        return;
      }
      const body = new FormData();
      body.set('model', model.value);
      body.set('image', upload.files[0]);
      for (const field of fields) {
        body.append('fields', field);
      }
      if (fields.length) {
        lastSelection = new Set(fields);
      }
      return runImportRequest({
        url: panel.dataset.generateUrl, body, message: 'Анализируем изображение…',
      }, (proposal) => {
        const count = applyProposal(proposal, fields);
        showStatus(status, count === null ? 'Подстановка отменена.' : 'Подставлено значений: ' + count + '.');
      });
    }

    refreshControls();
    window.addEventListener('pagehide', cancelGeneration);
    enabled.addEventListener('change', cancelGeneration);
    model.addEventListener('change', cancelGeneration);
    upload.addEventListener('change', (event) => {
      cancelGeneration();
      lastSelection = null;
      if (event.isTrusted && ready()) {
        generate();
      }
    });
    regenerate.addEventListener('click', chooseFields);

    edit.addEventListener('click', async () => {
      edit.disabled = true;
      try {
        const data = await request(panel.dataset.contextUrl);
        contextText.value = data.context;
        showStatus(contextStatus, '');
        saveAndGenerate.disabled = !ready();
        dialog.showModal();
        fitContextHeight();
        contextText.focus({preventScroll: true});
      } catch (error) {
        showStatus(status, error.message, 'error');
      } finally {
        edit.disabled = false;
      }
    });

    async function saveContext(regenerateAfterSave) {
      const body = new FormData();
      body.set('context', contextText.value);
      save.disabled = true;
      saveAndGenerate.disabled = true;
      showStatus(contextStatus, '');
      try {
        await request(panel.dataset.contextUrl, {body, token});
        dialog.close();
        if (regenerateAfterSave) {
          cancelGeneration();
          chooseFields();
        } else if (!generation) {
          showStatus(status, 'Общий контекст сохранён.');
        }
      } catch (error) {
        showStatus(contextStatus, error.message, 'error');
      } finally {
        save.disabled = false;
        saveAndGenerate.disabled = !ready();
      }
    }

    save.addEventListener('click', () => saveContext(false));
    saveAndGenerate.addEventListener('click', () => saveContext(true));
    dialog.querySelector('[data-close-dialog]').addEventListener('click', () => dialog.close());
  }

  function initializeModelForm(form) {
    const {api_type: apiType, model_id: modelId, request_body: body, api_key: apiKey} = form.elements;
    const templates = JSON.parse(element('request-body-templates').textContent);
    const fitBodyHeight = watchTextareaHeight(body);
    body.closest('details').addEventListener('toggle', fitBodyHeight);
    let activeApi = apiType.value;
    const drafts = new Map();

    function defaultBody() {
      const template = {...templates[apiType.value]};
      if ('model' in template && modelId.value.trim()) {
        template.model = modelId.value.trim();
      }
      return JSON.stringify(template, null, 2);
    }

    element('reset-request-body').addEventListener('click', () => {
      body.value = defaultBody();
      fitBodyHeight();
    });
    apiType.addEventListener('change', () => {
      drafts.set(activeApi, body.value);
      activeApi = apiType.value;
      body.value = drafts.get(activeApi) ?? defaultBody();
      fitBodyHeight();
    });

    if (form.hasAttribute('data-saved-key')) {
      const savedApiType = apiType.value;
      let keyEdited = false;

      function clearKeyOnApiTypeChange() {
        if (!keyEdited && apiType.value !== savedApiType) {
          apiKey.value = '';
          keyEdited = true;
        }
      }

      apiKey.addEventListener('input', () => { keyEdited = true; });
      apiType.addEventListener('change', clearKeyOnApiTypeChange);
      form.addEventListener('submit', clearKeyOnApiTypeChange);
    }
  }

  const modelForm = element('model-settings');
  if (modelForm) {
    initializeModelForm(modelForm);
  }
  const settings = element('settings');
  if (settings) {
    initializeSettings(settings);
  }
  const panel = element('import');
  if (panel) {
    initializeImport(panel);
  }
})();
