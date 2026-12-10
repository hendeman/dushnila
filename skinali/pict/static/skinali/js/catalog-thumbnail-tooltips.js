{
  const triggerSelector = '[data-catalog-thumbnail-tooltip]';

  if (document.querySelector(`${triggerSelector}, template[id^="finished-work-caption-"]`)) {
    const tooltip = document.createElement('span');
    tooltip.className = 'catalog-thumbnail-tooltip';
    tooltip.setAttribute('aria-hidden', 'true');
    tooltip.hidden = true;
    document.body.append(tooltip);

    let activeTrigger = null;
    let pointer = null;
    const labelObserver = new MutationObserver(updateTooltipLabel);

    function positionTooltip() {
      const gap = 12;
      const edge = 8;
      const width = tooltip.offsetWidth;
      const height = tooltip.offsetHeight;
      const viewport = document.documentElement;
      const anchor = pointer
        ? { right: pointer.x, top: pointer.y, bottom: pointer.y }
        : activeTrigger.getBoundingClientRect();
      const left = pointer ? anchor.right + gap : anchor.right - width;
      const below = anchor.bottom + gap;
      const top = below + height <= viewport.clientHeight - edge
        ? below
        : anchor.top - height - gap;

      tooltip.style.left = `${Math.max(edge, Math.min(left, viewport.clientWidth - width - edge))}px`;
      tooltip.style.top = `${Math.max(edge, Math.min(top, viewport.clientHeight - height - edge))}px`;
    }

    function updateTooltipLabel() {
      tooltip.textContent = activeTrigger.getAttribute('aria-label');
      positionTooltip();
    }

    function showTooltip(trigger, mousePosition = null) {
      labelObserver.disconnect();
      activeTrigger = trigger;
      pointer = mousePosition;
      tooltip.hidden = false;
      updateTooltipLabel();
      labelObserver.observe(trigger, { attributes: true, attributeFilter: ['aria-label'] });
    }

    function hideTooltip() {
      labelObserver.disconnect();
      tooltip.hidden = true;
      activeTrigger = null;
      pointer = null;
    }

    document.addEventListener('pointerover', (event) => {
      if (event.pointerType !== 'mouse') {
        return;
      }
      const trigger = event.target.closest(triggerSelector);
      if (trigger && !trigger.contains(event.relatedTarget)) {
        showTooltip(trigger, { x: event.clientX, y: event.clientY });
      }
    });

    document.addEventListener('pointermove', (event) => {
      if (pointer && event.pointerType === 'mouse' && activeTrigger.contains(event.target)) {
        pointer = { x: event.clientX, y: event.clientY };
        positionTooltip();
      }
    });

    document.addEventListener('pointerout', (event) => {
      if (pointer && event.pointerType === 'mouse' && activeTrigger.contains(event.target)
          && !activeTrigger.contains(event.relatedTarget)) {
        hideTooltip();
      }
    });

    document.addEventListener('focusin', (event) => {
      if (event.target.matches(`${triggerSelector}:focus-visible`)) {
        showTooltip(event.target);
      }
    });

    document.addEventListener('focusout', (event) => {
      if (!pointer && event.target === activeTrigger) {
        hideTooltip();
      }
    });

    document.addEventListener('keydown', (event) => {
      if (activeTrigger && event.key === 'Escape') {
        hideTooltip();
      }
    });

    window.addEventListener('resize', hideTooltip);
  }
}
