(() => {
  const FILTER_SCROLL_STORAGE_KEY = 'skinali:filter-scroll-position';
  const FILTER_LINK_SELECTOR = [
    '.catalog-categories a',
    '.list-pages-color a',
    'a.catalog-filter-summary__chip',
    '.mobile-filter-dialog a',
    '.finished-work-types a'
  ].join(', ');
  const triggers = document.querySelectorAll('[data-mobile-filter-open]');
  const mobileFilters = document.querySelector('.mobile-catalog-filters');
  const dialogScrollPositions = new WeakMap();

  function getPageKey(url) {
    const query = new URLSearchParams(url.search).toString();
    return query ? `${url.pathname}?${query}` : url.pathname;
  }

  function getScrollPosition() {
    return { left: window.scrollX, top: window.scrollY };
  }

  function getMobileFiltersTop() {
    return mobileFilters?.getClientRects().length
      ? mobileFilters.getBoundingClientRect().top
      : null;
  }

  function saveScrollPosition(targetUrl, source) {
    if (targetUrl.origin !== window.location.origin) {
      return;
    }

    const position = dialogScrollPositions.get(source.closest('.mobile-filter-dialog'))
      ?? getScrollPosition();
    try {
      window.sessionStorage.setItem(FILTER_SCROLL_STORAGE_KEY, JSON.stringify({
        pageKey: getPageKey(targetUrl),
        ...position
      }));
    } catch (error) {
      // Недоступный sessionStorage не должен мешать обычному переходу.
    }
  }

  function rememberScrollPosition(event) {
    const link = event.currentTarget;
    if (
      event.defaultPrevented
      || event.button !== 0
      || event.ctrlKey
      || event.metaKey
      || event.shiftKey
      || event.altKey
      || link.target === '_blank'
    ) {
      return;
    }

    const targetUrl = new URL(link.href, window.location.href);
    saveScrollPosition(targetUrl, link);
  }

  function getFormTargetUrl(form) {
    const targetUrl = new URL(form.action, window.location.href);
    targetUrl.search = '';
    new FormData(form).forEach((value, name) => {
      targetUrl.searchParams.append(name, value);
    });
    return targetUrl;
  }

  function restoreScrollPosition() {
    let savedScroll;
    try {
      savedScroll = JSON.parse(
        window.sessionStorage.getItem(FILTER_SCROLL_STORAGE_KEY) || 'null'
      );
      window.sessionStorage.removeItem(FILTER_SCROLL_STORAGE_KEY);
    } catch (error) {
      return;
    }

    if (
      !savedScroll
      || savedScroll.pageKey !== getPageKey(window.location)
      || !Number.isFinite(savedScroll.left)
      || !Number.isFinite(savedScroll.top)
    ) {
      return;
    }

    const previousScrollRestoration = window.history.scrollRestoration;
    window.history.scrollRestoration = 'manual';
    let userInteracted = false;
    const markInteraction = () => {
      userInteracted = true;
    };
    const interactionEvents = ['wheel', 'touchstart', 'keydown', 'pointerdown'];
    interactionEvents.forEach((eventName) => {
      window.addEventListener(eventName, markInteraction, { once: true, passive: true });
    });

    const restore = () => {
      if (userInteracted) {
        return;
      }

      // Заголовок и описание могут изменить положение фильтров на новой странице.
      const filterTop = getMobileFiltersTop();
      const top = filterTop !== null && Number.isFinite(savedScroll.filterTop)
        ? window.scrollY + filterTop - savedScroll.filterTop
        : savedScroll.top;
      window.scrollTo(savedScroll.left, top);
    };

    if (document.currentScript?.hasAttribute('data-restore-scroll-early')) {
      restore();
    }

    window.requestAnimationFrame(() => {
      restore();
      window.requestAnimationFrame(restore);
    });
    window.addEventListener('load', () => {
      window.requestAnimationFrame(() => {
        restore();
        window.history.scrollRestoration = previousScrollRestoration;
      });
    }, { once: true });
  }

  document.querySelectorAll(FILTER_LINK_SELECTOR).forEach((link) => {
    link.addEventListener('click', rememberScrollPosition);
  });

  document.querySelectorAll('[data-mobile-color-form]').forEach((form) => {
    const checkboxes = Array.from(
      form.querySelectorAll('[data-mobile-color-checkbox]')
    );
    const allColorsButton = form.querySelector('[data-mobile-color-clear]');
    const allColorsCheck = form.querySelector('[data-mobile-color-all-check]');
    const colorCount = form.querySelector('[data-mobile-color-count]');
    const maxColors = Number.parseInt(form.dataset.maxColors, 10) || 3;

    const updateColorSelection = () => {
      const selectedCount = checkboxes.filter((checkbox) => checkbox.checked).length;

      checkboxes.forEach((checkbox) => {
        const item = checkbox.closest('.mobile-filter-dialog__item--color');
        const check = item?.querySelector('[data-mobile-color-check]');
        const isDisabled = !checkbox.checked && selectedCount >= maxColors;
        checkbox.disabled = isDisabled;
        item?.classList.toggle('is-selected', checkbox.checked);
        item?.classList.toggle('is-disabled', isDisabled);
        if (item) {
          item.setAttribute('aria-disabled', isDisabled ? 'true' : 'false');
        }
        if (check) {
          check.hidden = !checkbox.checked;
        }
      });

      const allColorsSelected = selectedCount === 0;
      allColorsButton?.classList.toggle('is-selected', allColorsSelected);
      if (allColorsButton) {
        if (allColorsSelected) {
          allColorsButton.setAttribute('aria-current', 'true');
        } else {
          allColorsButton.removeAttribute('aria-current');
        }
      }
      if (allColorsCheck) {
        allColorsCheck.hidden = !allColorsSelected;
      }
      if (colorCount) {
        colorCount.textContent = allColorsSelected ? '' : `${selectedCount} из ${maxColors}`;
      }
    };

    const clearColorSelection = () => {
      checkboxes.forEach((checkbox) => {
        checkbox.disabled = false;
        checkbox.checked = false;
      });
      updateColorSelection();
    };

    checkboxes.forEach((checkbox) => {
      checkbox.addEventListener('change', updateColorSelection);
    });
    allColorsButton?.addEventListener('click', clearColorSelection);
    form.addEventListener('submit', () => {
      saveScrollPosition(getFormTargetUrl(form), form);
    });
    form.closest('dialog')?.addEventListener('close', () => {
      form.reset();
      updateColorSelection();
    });
    updateColorSelection();
  });

  restoreScrollPosition();

  function setExpanded(dialogId, isExpanded) {
    document.querySelectorAll(`[data-mobile-filter-open="${dialogId}"]`).forEach((trigger) => {
      trigger.setAttribute('aria-expanded', isExpanded ? 'true' : 'false');
    });
  }

  function closeDialog(dialog) {
    if (typeof dialog.close === 'function') {
      dialog.close();
    } else {
      dialog.removeAttribute('open');
      dialog.dispatchEvent(new Event('close'));
    }
  }

  function updateDialogScrollButton(dialog) {
    const button = dialog.querySelector('[data-mobile-filter-scroll-down]');
    const list = dialog.querySelector('.mobile-filter-dialog__list');
    if (!button || !list) {
      return;
    }

    const remainingScroll = list.scrollHeight - list.clientHeight - list.scrollTop;
    button.hidden = !dialog.hasAttribute('open') || remainingScroll <= 1;
  }

  function scheduleDialogScrollButtonUpdate(dialog) {
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => updateDialogScrollButton(dialog));
    });
  }

  triggers.forEach((trigger) => {
    trigger.setAttribute('aria-expanded', 'false');
    trigger.addEventListener('click', () => {
      const dialogId = trigger.dataset.mobileFilterOpen;
      const dialog = document.getElementById(dialogId);
      if (!dialog || dialog.hasAttribute('open')) {
        return;
      }

      dialogScrollPositions.set(dialog, {
        ...getScrollPosition(),
        filterTop: getMobileFiltersTop()
      });
      setExpanded(dialogId, true);
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
      scheduleDialogScrollButtonUpdate(dialog);
    });
  });

  document.querySelectorAll('.mobile-filter-dialog').forEach((dialog) => {
    const scrollDownButton = dialog.querySelector('[data-mobile-filter-scroll-down]');
    const list = dialog.querySelector('.mobile-filter-dialog__list');

    dialog.querySelectorAll('[data-mobile-filter-close]').forEach((button) => {
      button.addEventListener('click', () => closeDialog(dialog));
    });

    scrollDownButton?.addEventListener('click', () => {
      list?.scrollBy({
        top: Math.round(list.clientHeight * 0.75),
        behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches
          ? 'auto'
          : 'smooth'
      });
    });

    list?.addEventListener('scroll', () => updateDialogScrollButton(dialog), {
      passive: true
    });
    window.addEventListener('resize', () => scheduleDialogScrollButtonUpdate(dialog));

    dialog.addEventListener('close', () => {
      dialogScrollPositions.delete(dialog);
      setExpanded(dialog.id, false);
      if (scrollDownButton) {
        scrollDownButton.hidden = true;
      }
    });
  });
})();
