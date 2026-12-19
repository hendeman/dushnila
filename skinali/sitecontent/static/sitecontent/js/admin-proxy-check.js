(() => {
  const form = document.getElementById('admin-proxy-check-form');
  if (!form) {
    return;
  }
  const check = document.getElementById('admin-proxy-check');
  const url = document.getElementById('admin-proxy-check-url');
  const submit = document.getElementById('admin-check-proxy');
  const status = document.getElementById('admin-proxy-check-status');
  const edit = document.getElementById(form.dataset.editButton);
  const timeout = Number(check.dataset.timeout);

  function showStatus(text, state = '') {
    status.hidden = !text;
    status.textContent = text;
    status.dataset.state = state;
  }

  url.addEventListener('input', () => showStatus(''));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) {
      return;
    }
    if (!url.value.trim()) {
      url.value = url.placeholder;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout * 1000);
    submit.disabled = true;
    if (edit) {
      edit.disabled = true;
    }
    url.readOnly = true;
    showStatus('Проверяем подключение…', 'pending');
    try {
      const response = await fetch(form.action, {method: 'POST', body: new FormData(form), signal: controller.signal});
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.working || result.http_status !== 200) {
        showStatus('Проверка не пройдена. ' + (result.error || 'Повторите попытку.'), 'error');
        return;
      }
      url.value = result.proxy_check_url;
      const elapsed = (result.elapsed_ms / 1000).toLocaleString('ru-RU', {
        minimumFractionDigits: 2, maximumFractionDigits: 3,
      });
      showStatus('Прокси работает · HTTP 200 · ' + elapsed + ' с', 'success');
    } catch (error) {
      const message = controller.signal.aborted ? 'Нет ответа за ' + timeout + ' секунд.' :
        'Не удалось получить результат. Повторите проверку.';
      showStatus('Проверка не пройдена. ' + message, 'error');
    } finally {
      clearTimeout(timer);
      submit.disabled = false;
      if (edit) {
        edit.disabled = false;
      }
      url.readOnly = false;
    }
  });
})();
