(() => {
  'use strict';

  const normalizeLink = (value, bareLink) => {
    const address = value.trim();
    if (/[\s\u0000-\u001f\\]/u.test(address) || address.startsWith('//')) return null;
    if (!address || address.startsWith('/') || address.startsWith('#')) return address;
    const url = bareLink?.test(address) ? `https://${address}` : address;
    if (!/^(?:https?:\/\/[^/]|mailto:[^/])/i.test(url)) return null;
    try {
      const { protocol, hostname, pathname } = new URL(url);
      return (protocol === 'mailto:' ? pathname : hostname) ? url : null;
    } catch {
      return null;
    }
  };

  const registerFormats = (field) => {
    const Font = Quill.import('attributors/class/font');
    Font.whitelist = field.dataset.fonts.split(',');
    const Color = Quill.import('attributors/class/color');
    Color.whitelist = field.dataset.colors.split(',');
    const Background = Quill.import('attributors/class/background');
    Background.whitelist = field.dataset.backgrounds.split(',');
    const {ClassAttributor, Scope} = Quill.import('parchment');
    const lineHeight = new ClassAttributor('lineheight', 'ql-lineheight', {
      scope: Scope.BLOCK,
      whitelist: field.dataset.lineHeights.split(','),
    });
    // У Quill по умолчанию каждая ссылка получает target="_blank".
    // Храним выбор вместе с адресом в Delta, чтобы он участвовал в отмене и повторе.
    class EditorLink extends Quill.import('formats/link') {
      static create(value) {
        const node = super.create(value.href ?? value);
        if (!value.newWindow) node.removeAttribute('target');
        return node;
      }

      static formats(node) {
        const href = super.formats(node);
        return href && node.target === '_blank' ? {href, newWindow: true} : href;
      }

      format(name, value) {
        if (name === 'link' && value) this.replaceWith(name, value);
        else super.format(name, value);
      }
    }
    for (const format of [Font, Color, Background, lineHeight, EditorLink]) {
      Quill.register(format, true);
    }
    return {Font, Color, Background, lineHeight};
  };

  const editorHTML = (editor) => {
    const html = editor.getSemanticHTML();
    // Quill строит вложенные списки заново и опускает классы элементов li.
    if (!editor.root.querySelector('li[class*="ql-lineheight-"]')) return html;
    const template = document.createElement('template');
    template.innerHTML = html;
    const items = editor.root.querySelectorAll('li');
    let index = 0;
    for (const item of template.content.querySelectorAll('li')) {
      // При пропуске уровня отступа Quill добавляет пустой родительский пункт.
      if (item.firstChild?.matches?.('ol, ul')) continue;
      const height = Quill.find(items[index++])?.formats().lineheight;
      if (height) item.classList.add(`ql-lineheight-${height}`);
    }
    return template.innerHTML;
  };

  const bindLinkInput = (field, editor) => {
    const tooltip = editor.theme.tooltip;
    const input = tooltip.textbox;
    const pattern = field.dataset.bareLinkPattern;
    const bareLink = pattern ? new RegExp(pattern, 'i') : null;
    const error = document.createElement('span');
    error.className = 'quill-field__link-error';
    error.setAttribute('role', 'alert');
    error.textContent = 'Укажите адрес сайта, например odium.by, или путь, например /skinali/.';
    const label = document.createElement('label');
    label.className = 'quill-field__link-window';
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    label.append(checkbox, 'Открывать в новом окне');
    tooltip.root.append(label, error);
    input.dataset.link = 'https://example.com';
    input.setAttribute('aria-label', 'Адрес ссылки');
    const clearError = () => {
      error.hidden = true;
      input.removeAttribute('aria-invalid');
    };
    clearError();
    const edit = tooltip.edit.bind(tooltip);
    tooltip.edit = (mode, preview) => {
      clearError();
      checkbox.checked = Boolean(tooltip.linkRange && editor.getFormat(tooltip.linkRange).link?.newWindow);
      edit(mode, preview);
    };
    // «Сохранить» и Enter вызывают один метод встроенного окна Snow.
    tooltip.save = () => {
      const url = normalizeLink(input.value, bareLink);
      if (url === null) {
        error.hidden = false;
        input.setAttribute('aria-invalid', 'true');
        input.focus();
        return;
      }
      const range = tooltip.linkRange || editor.selection.savedRange;
      const value = url && checkbox.checked ? {href: url, newWindow: true} : url;
      const {scrollTop} = editor.root;
      tooltip.restoreFocus();
      editor.formatText(range, 'link', value || false, 'user');
      editor.root.scrollTop = scrollTop;
      delete tooltip.linkRange;
      input.value = '';
      tooltip.hide();
    };
    input.addEventListener('input', clearError);
    checkbox.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === 'Escape') {
        event.preventDefault();
        if (event.key === 'Enter') tooltip.save();
        else tooltip.cancel();
      }
    });
  };

  const bindDialog = (field, dialog, textarea, editor, label) => {
    const summary = field.querySelector('[data-quill-summary]');
    const preview = summary.querySelector('[data-quill-preview]');
    const opener = summary.querySelector('[data-quill-open]');
    if (label) {
      preview.setAttribute('aria-label', label);
      opener.setAttribute('aria-label', `Редактировать поле «${label}»`);
      dialog.querySelector('[data-quill-dialog-title]').textContent = label;
    }
    opener.addEventListener('click', () => {
      dialog.showModal();
      editor.setContents(editor.clipboard.convert({html: textarea.value}), 'silent');
      editor.history.clear();
      editor.setSelection(0, 0, 'silent');
    });
    dialog.querySelector('[data-quill-apply]').addEventListener('click', () => {
      const text = editor.getText().trim();
      textarea.value = text ? editorHTML(editor) : '';
      preview.value = text;
      dialog.close();
    });
    dialog.querySelector('[data-quill-cancel]').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => {
      editor.theme.tooltip.hide();
      delete editor.theme.tooltip.linkRange;
      opener.focus({preventScroll: true});
    });
    summary.hidden = false;
  };

  const initialize = () => {
    if (!window.Quill) return;
    const fields = document.querySelectorAll('[data-quill-field]:not([data-initialized])');
    if (!fields.length) return;
    const {Font, Color, Background, lineHeight} = registerFormats(fields[0]);
    fields.forEach((field) => {
      field.dataset.initialized = 'true';
      const textarea = field.querySelector('textarea');
      const target = field.querySelector('[data-quill-editor]');
      const dialog = field.querySelector('[data-quill-dialog]');
      if (dialog && typeof dialog.showModal !== 'function') return;
      const picker = field.querySelector('[data-quill-image]');
      const status = field.querySelector('[data-quill-status]');
      const form = field.closest('form');
      let uploading = false;

      const editor = new Quill(target, {
        theme: 'snow',
        bounds: dialog || document.body,
        placeholder: field.dataset.placeholder || 'Напишите текст статьи…',
        formats: ['header', 'bold', 'italic', 'underline', 'strike', 'list', 'blockquote',
          'link', 'align', 'indent', 'lineheight', 'font', 'size', 'color', 'background', ...(picker ? ['image'] : [])],
        modules: {
          toolbar: {
            container: [
              [{header: [2, 3, false]}],
              [{font: [false, ...Font.whitelist]}, {size: ['small', false, 'large', 'huge']}],
              ['bold', 'italic', 'underline', 'strike'],
              [{color: [false, ...Color.whitelist]}, {background: [false, ...Background.whitelist]}],
              [{list: 'ordered'}, {list: 'bullet'}, 'blockquote'],
              [{align: []}, {indent: '-1'}, {indent: '+1'}, {lineheight: [false, ...lineHeight.whitelist]}],
              ['link', ...(picker ? ['image'] : []), 'clean'],
            ],
            handlers: picker ? {image: () => { if (!uploading) picker.click(); }} : {},
          },
          history: {userOnly: true},
        },
      });
      // Интервал родительского пункта не должен переходить на вложенные пункты.
      editor.clipboard.addMatcher('li ul, li ol', (list, delta) => {
        if (list.closest('li[class*="ql-lineheight-"]')) {
          for (const op of delta.ops) {
            op.attributes ??= {};
            op.attributes.lineheight ??= false;
          }
        }
        return delta;
      });
      textarea.hidden = true;
      const content = target.querySelector('.ql-editor');
      const label = textarea.labels[0]?.textContent.trim().replace(/:$/, '');
      content.setAttribute('aria-label', label || 'Текст статьи');
      content.setAttribute('aria-multiline', 'true');
      content.setAttribute('role', 'textbox');
      content.setAttribute('spellcheck', 'true');
      const sync = () => { textarea.value = editorHTML(editor); };
      if (dialog) {
        bindDialog(field, dialog, textarea, editor, label);
      } else {
        editor.setContents(editor.clipboard.convert({html: textarea.value}), 'silent');
        editor.on('text-change', sync);
      }

      const labels = {bold: 'Полужирный', italic: 'Курсив', underline: 'Подчёркнутый',
        strike: 'Зачёркнутый', blockquote: 'Цитата', link: 'Ссылка', image: 'Загрузить изображение',
        clean: 'Сбросить оформление', header: 'Заголовок', font: 'Шрифт', size: 'Размер текста',
        color: 'Цвет текста', background: 'Выделение маркером',
        align: 'Выравнивание', list: 'Список', indent: 'Отступ', lineheight: 'Межстрочный интервал'};
      const toolbar = field.querySelector('.ql-toolbar');
      toolbar.querySelectorAll('button, .ql-picker').forEach((element) => {
        const key = Object.keys(labels).find((name) => element.classList.contains(`ql-${name}`));
        if (key) {
          element.setAttribute('title', labels[key]);
          element.setAttribute('aria-label', labels[key]);
        }
      });
      const backgroundLabels = {yellow: 'Жёлтый', green: 'Зелёный', blue: 'Голубой',
        pink: 'Розовый', orange: 'Оранжевый'};
      toolbar.querySelectorAll('.ql-background .ql-picker-item').forEach((element) => {
        const label = backgroundLabels[element.dataset.value] || 'Убрать выделение';
        element.setAttribute('title', label);
        element.setAttribute('aria-label', label);
      });
      const spacing = toolbar.querySelector('.ql-lineheight.ql-picker');
      spacing.querySelector('.ql-picker-label').setAttribute('aria-label', labels.lineheight);
      spacing.querySelectorAll('.ql-picker-item').forEach((item) => {
        const value = item.dataset.value;
        const label = value ? (Number(value) / 100).toLocaleString('ru-RU') : 'По умолчанию';
        item.dataset.label = label;
        item.textContent = label;
      });
      bindLinkInput(field, editor);

      const uploadImage = async (file, range) => {
        if (uploading) return;
        if (file.size > 5 * 1024 * 1024) {
          status.textContent = 'Изображение должно быть не больше 5 МБ.';
          return;
        }
        uploading = true;
        status.textContent = 'Изображение загружается…';
        editor.enable(false);
        try {
          const data = new FormData();
          data.append('image', file);
          const response = await fetch(field.dataset.uploadUrl, {
            method: 'POST', body: data, credentials: 'same-origin',
            headers: {'X-CSRFToken': form.querySelector('[name="csrfmiddlewaretoken"]').value},
          });
          if (!response.headers.get('Content-Type')?.includes('application/json')) {
            throw new Error('Войдите в админку и повторите загрузку.');
          }
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || 'Не удалось загрузить изображение.');
          const index = Math.min(range?.index ?? editor.getLength() - 1, editor.getLength() - 1);
          editor.enable(true);
          editor.insertEmbed(index, 'image', result.url, 'user');
          editor.getLeaf(index)[0]?.domNode?.setAttribute('alt', 'Изображение к статье');
          sync();
          editor.setSelection(index + 1, 0, 'silent');
          status.textContent = 'Изображение добавлено.';
        } catch (error) {
          status.textContent = error.message || 'Не удалось загрузить изображение.';
        } finally {
          uploading = false;
          editor.enable(true);
          picker.value = '';
        }
      };

      picker?.addEventListener('change', () => {
        if (picker.files[0]) uploadImage(picker.files[0], editor.getSelection());
      });
      // Вставка файла и перетягивание используют тот же защищённый серверный маршрут.
      content.addEventListener('paste', (event) => {
        const file = [...(event.clipboardData?.files || [])].find((item) => item.type.startsWith('image/'));
        if (file) {
          event.preventDefault();
          event.stopImmediatePropagation();
          if (picker) uploadImage(file, editor.getSelection());
        }
      }, true);
      content.addEventListener('dragover', (event) => {
        if (event.dataTransfer?.types.includes('Files')) event.preventDefault();
      });
      content.addEventListener('drop', (event) => {
        if (event.dataTransfer?.files.length) {
          event.preventDefault();
          event.stopImmediatePropagation();
          if (picker) uploadImage(event.dataTransfer.files[0], editor.getSelection());
        }
      }, true);
      // Скрытое обязательное textarea проверяет сервер; иначе браузер не сможет дать ему фокус.
      textarea.required = false;
      form.addEventListener('submit', (event) => {
        if (dialog) {
          if (dialog.open) {
            event.preventDefault();
            event.stopImmediatePropagation();
          }
          return;
        }
        sync();
        if (uploading) {
          event.preventDefault();
          event.stopImmediatePropagation();
          status.textContent = 'Дождитесь загрузки изображения и сохраните статью.';
        }
      }, true);
    });
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initialize);
  else initialize();
})();
