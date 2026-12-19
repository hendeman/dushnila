(() => {
  'use strict';

  const storageKey = 'pict.ai.fieldChoices';
  const fields = ['alt', 'page_description', 'seo_h1', 'seo_title', 'seo_description'];

  function readDraft() {
    try {
      return JSON.parse(sessionStorage.getItem(storageKey));
    } catch {
      return null;
    }
  }

  function clearDraft() {
    try {
      sessionStorage.removeItem(storageKey);
    } catch {
      // При запрете хранилища варианты доступны в открытой форме.
    }
  }

  function photoKey(file) {
    return file && JSON.stringify([file.name, file.size, file.lastModified]);
  }

  function validChoices(row) {
    return Array.isArray(row?.values) && row.values.length > 0 &&
      row.values.every((text) => typeof text === 'string') && typeof row.manual === 'string' &&
      Number.isInteger(row.selected) && row.selected >= -1 && row.selected < row.values.length;
  }

  function createTooltip() {
    // У строк Django Admin задан overflow: hidden.
    const tip = document.createElement('div');
    const text = document.createElement('div');
    tip.id = 'pict-ai-choice-tooltip';
    tip.setAttribute('role', 'tooltip');
    tip.hidden = true;
    tip.append(text);
    document.body.append(tip);
    let active = null;

    function hide() {
      active?.removeAttribute('aria-describedby');
      active = null;
      tip.hidden = true;
      text.textContent = '';
    }

    function show(button, value) {
      if (button.disabled || button === active) {
        return;
      }
      hide();
      active = button;
      text.textContent = value;
      button.setAttribute('aria-describedby', tip.id);
      const {top, bottom, left, width} = button.getBoundingClientRect();
      const viewport = document.documentElement;
      const edge = 8;
      const above = top - edge;
      const below = viewport.clientHeight - bottom - edge;
      text.style.maxHeight = Math.max(above, below) - edge + 'px';
      tip.hidden = false;
      text.scrollTop = 0;
      const height = tip.offsetHeight;
      const center = left + width / 2;
      const x = Math.max(edge, Math.min(center - tip.offsetWidth / 2, viewport.clientWidth - tip.offsetWidth - edge));
      const placeBelow = height > above && below > above;
      tip.classList.toggle('below', placeBelow);
      tip.style.setProperty('--arrow-x', center - x + 'px');
      tip.style.left = x + 'px';
      tip.style.top = (placeBelow ? bottom : top - height) + 'px';
    }

    function bind(button, getText) {
      button.addEventListener('pointerenter', (event) => {
        if (event.pointerType !== 'touch') {
          show(button, getText());
        }
      });
      button.addEventListener('pointerleave', (event) => {
        if (active === button && !tip.contains(event.relatedTarget)) {
          hide();
        }
      });
      button.addEventListener('focus', () => {
        if (button.matches(':focus-visible')) {
          show(button, getText());
        }
      });
      button.addEventListener('blur', () => {
        if (active === button) {
          hide();
        }
      });
    }

    tip.addEventListener('pointerleave', (event) => {
      if (event.relatedTarget !== active) {
        hide();
      }
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        hide();
      }
    });
    window.addEventListener('resize', hide);
    window.addEventListener('scroll', (event) => {
      if (active && event.target !== text) {
        hide();
      }
    }, true);
    return {bind, hide};
  }

  function initialize(panel, applyProposal) {
    const upload = document.getElementById('id_photo');
    const scope = document.getElementById('pict-json-import').dataset.scope;
    const labels = JSON.parse(document.getElementById('pict-import-labels').textContent);
    const bound = panel.dataset.bound === 'true';
    const reload = performance.getEntriesByType('navigation')[0]?.type === 'reload';
    const draft = (bound || reload) && readDraft();
    const rows = {};
    const controls = new Map();
    const previousPhotoFields = new Set();
    const tooltip = createTooltip();
    let photo = photoKey(upload.files[0]);
    let writing = false;

    function reset() {
      tooltip.hide();
      for (const [field, row] of Object.entries(rows)) {
        const {group} = controls.get(field);
        if (row.selected >= 0) {
          // Подпись от прежней фотографии не должна стать ручной правкой новой.
          previousPhotoFields.add(field);
        }
        group.replaceChildren();
        group.hidden = true;
        delete rows[field];
      }
      clearDraft();
    }

    function programmaticChange(change) {
      writing = true;
      try {
        return change();
      } finally {
        writing = false;
      }
    }

    function write(input, value) {
      programmaticChange(() => {
        input.value = value;
        input.dispatchEvent(new Event('input', {bubbles: true}));
        input.dispatchEvent(new Event('change', {bubbles: true}));
      });
    }

    function update(field) {
      const {group, manual} = controls.get(field);
      const row = rows[field];
      manual.hidden = !row.manual.trim();
      group.hidden = row.values.length === 1 && manual.hidden && row.selected === 0;
      tooltip.hide();
      for (const button of group.children) {
        button.disabled = Number(button.value) === row.selected;
        button.setAttribute('aria-pressed', String(button.disabled));
      }
    }

    function render(field) {
      const {input, group, manual} = controls.get(field);
      const row = rows[field];
      if (!group.parentNode) {
        const wrapper = document.createElement('div');
        wrapper.className = 'pict-ai-field-with-choices';
        input.before(wrapper);
        wrapper.append(input, group);
      }
      group.replaceChildren();
      row.values.forEach((value, index) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.value = String(index);
        button.textContent = String(index + 1);
        tooltip.bind(button, () => value);
        button.setAttribute('aria-label', labels[field] + ', вариант ИИ ' + (index + 1));
        button.setAttribute('aria-controls', input.id);
        group.append(button);
      });
      group.append(manual);
      update(field);
    }

    for (const field of fields) {
      const input = document.getElementById('id_' + field);
      if (!input) {
        continue;
      }
      const group = document.createElement('div');
      group.className = 'pict-ai-choices';
      group.setAttribute('role', 'group');
      group.setAttribute('aria-label', 'Варианты для поля «' + labels[field] + '»');
      const manual = document.createElement('button');
      manual.type = 'button';
      manual.value = '-1';
      manual.textContent = 'Мой текст';
      manual.setAttribute('aria-controls', input.id);
      tooltip.bind(manual, () => rows[field].manual);
      controls.set(field, {input, group, manual});

      group.addEventListener('click', ({target}) => {
        if (target.type !== 'button' || target.disabled) {
          return;
        }
        const row = rows[field];
        row.selected = Number(target.value);
        write(input, row.values[row.selected] ?? row.manual);
        update(field);
      });
      input.addEventListener('input', () => {
        if (writing) {
          return;
        }
        previousPhotoFields.delete(field);
        const row = rows[field];
        if (row) {
          row.manual = input.value;
          row.selected = -1;
          update(field);
        }
      });
    }

    if (draft && draft.scope === scope && (!photo || photo === draft.photo)) {
      photo = draft.photo;
      for (const [field, {input}] of controls) {
        const row = draft.rows?.[field];
        if (!validChoices(row)) {
          continue;
        }
        rows[field] = row;
        const value = row.values[row.selected] ?? row.manual;
        if (!bound && !input.value) {
          write(input, value);
        } else if (input.value !== value) {
          row.manual = input.value;
          row.selected = -1;
        }
        render(field);
      }
    }
    clearDraft();

    upload.addEventListener('change', () => {
      const next = photoKey(upload.files[0]);
      if (next !== photo) {
        reset();
        photo = next;
      }
    });

    // Передаём варианты только следующей загрузке этой формы в той же вкладке.
    window.addEventListener('pagehide', () => {
      if (Object.keys(rows).length) {
        try {
          sessionStorage.setItem(storageKey, JSON.stringify({scope, photo, rows}));
        } catch {
          clearDraft();
        }
      }
    });
    window.addEventListener('pageshow', (event) => {
      if (event.persisted && !readDraft()) {
        reset();
      }
    });

    window.pictApplyAIProposal = (proposal, selected = []) => {
      const before = new Map();
      for (const [field, {input}] of controls) {
        if ((!selected.length || selected.includes(field)) && typeof proposal.values[field] === 'string') {
          before.set(field, input.value);
        }
      }
      const count = programmaticChange(() => applyProposal(proposal, selected));
      if (count === null) {
        return null;
      }
      for (const [field, original] of before) {
        const value = controls.get(field).input.value;
        if (!value.trim() || value === original) {
          continue;
        }
        const manual = previousPhotoFields.has(field) ? '' : original;
        const row = rows[field] ??= {manual, values: []};
        const index = row.values.indexOf(value);
        row.selected = index === -1 ? row.values.push(value) - 1 : index;
        render(field);
      }
      return count;
    };
  }

  document.addEventListener('DOMContentLoaded', () => {
    const panel = document.getElementById('pict-ai-import');
    if (panel && document.getElementById('pict-ai-model') && window.pictApplyImportProposal) {
      initialize(panel, window.pictApplyImportProposal);
    } else if (!document.body.classList.contains('popup')) {
      // После сохранения Django открывает список изображений или карточку.
      clearDraft();
    }
  });
})();
