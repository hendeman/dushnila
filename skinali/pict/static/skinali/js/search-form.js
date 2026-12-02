const searchClearButton = document.querySelector('.site-search__clear');
const searchInput = searchClearButton?.form.querySelector('input[type="search"]');

if (searchInput) {
  searchClearButton.addEventListener('click', () => {
    searchInput.value = '';
    searchInput.focus();
    searchInput.dispatchEvent(new Event('input', { bubbles: true }));
  });

  searchClearButton.form.classList.add('has-custom-clear');
  searchClearButton.hidden = false;
}
