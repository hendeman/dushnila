const searchClearButton = document.querySelector('.site-search__clear');
const searchForm = searchClearButton?.form;
const searchInput = searchForm?.querySelector('input[type="search"]');
const searchSubmitButton = searchForm?.querySelector('.site-search__submit');

if (searchInput && searchSubmitButton) {
  const updateSubmitState = () => {
    searchSubmitButton.disabled = !searchInput.value.trim();
  };

  searchInput.addEventListener('input', updateSubmitState);
  searchInput.addEventListener('change', updateSubmitState);
  window.addEventListener('pageshow', updateSubmitState);
  searchForm.addEventListener('submit', (event) => {
    updateSubmitState();
    if (searchSubmitButton.disabled) event.preventDefault();
  });

  searchClearButton.addEventListener('click', () => {
    searchInput.value = '';
    searchInput.focus();
    searchInput.dispatchEvent(new Event('input', { bubbles: true }));
  });

  searchForm.classList.add('has-custom-clear');
  searchClearButton.hidden = false;
  updateSubmitState();
}
