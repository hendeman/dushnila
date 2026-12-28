(() => {
  document.querySelectorAll('[data-pagination-jump]').forEach((form) => {
    const input = form.elements.page;
    const submitButton = form.querySelector('button[type="submit"]');
    const lastPage = Number(form.dataset.lastPage);

    function normalizePage() {
      const digits = input.value.replace(/[^0-9]/g, '');
      const page = digits ? Math.min(lastPage, Math.max(1, Number(digits))) : null;
      const value = page === null ? '' : String(page);
      if (value !== input.value) input.value = value;
      submitButton.disabled = page === null;
      return page;
    }

    input.addEventListener('input', normalizePage);
    window.addEventListener('pageshow', normalizePage);

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const page = normalizePage();
      if (page === null) return;

      const target = new URL(form.dataset.pageUrl, window.location.href);
      target.searchParams.set('page', page);
      window.location.assign(target.href);
    });

    normalizePage();
    form.hidden = false;
  });
})();
