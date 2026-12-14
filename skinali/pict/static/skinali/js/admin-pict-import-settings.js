(() => {
  'use strict';

  const form = document.getElementById('pict-import-settings');
  const example = document.getElementById('pict-import-example');
  const entries = Object.entries(JSON.parse(document.getElementById('pict-import-examples').textContent));
  const boxes = Array.from(form.querySelectorAll('input[name="enabled_fields"]'));
  const tagSetting = document.getElementById('pict-import-tag-setting');
  const createTags = form.elements.create_missing_tags;
  const copyStatus = document.getElementById('pict-import-copy-status');

  function updateExample() {
    const enabled = new Set(boxes.filter((box) => box.checked).map((box) => box.value));
    example.value = JSON.stringify(Object.fromEntries(entries.filter(([key]) => enabled.has(key))), null, 2);
    tagSetting.hidden = !enabled.has('tags');
    createTags.disabled = tagSetting.hidden;
    copyStatus.textContent = '';
  }

  form.addEventListener('change', updateExample);
  document.getElementById('pict-import-copy').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(example.value);
      copyStatus.textContent = 'Шаблон скопирован.';
    } catch {
      example.focus();
      example.select();
      copyStatus.textContent = 'Шаблон выделен. Скопируйте его с клавиатуры.';
    }
  });
  updateExample();
})();
