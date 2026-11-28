/**
 * Layout Audit Script (DevTools Console)
 * Paste into Chrome/Edge DevTools console at any viewport to detect:
 *  1. Horizontal page overflow
 *  2. Elements extending outside the viewport or their parent card
 *  3. Clipped text (scrollWidth > clientWidth) on buttons, pills, selects, inputs, and table cells
 *  4. Overlapping bounding boxes among sibling controls in toolbars
 *  5. Tap targets < 44px on narrow viewports (< 576px)
 */
(function runLayoutAudit() {
  const vw = window.innerWidth;
  const issues = [];

  if (document.documentElement.scrollWidth > vw + 1) {
    issues.push({
      type: 'PAGE_OVERFLOW',
      detail: `scrollWidth (${document.documentElement.scrollWidth}px) > viewport (${vw}px)`,
    });
  }

  document.querySelectorAll('.btn, .status-pill, select, input, .custom-table td, .custom-table th').forEach((el) => {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;

    if (rect.right > vw + 1) {
      issues.push({
        type: 'OUTSIDE_VIEWPORT',
        el: el.tagName + (el.className ? '.' + String(el.className).split(' ').join('.') : ''),
        detail: `right=${Math.round(rect.right)} > vw=${vw}`,
      });
    }

    if (el.scrollWidth > el.clientWidth + 2 && window.getComputedStyle(el).textOverflow !== 'ellipsis') {
      issues.push({
        type: 'CLIPPED_TEXT',
        el: el.tagName + ' "' + (el.textContent || '').trim().slice(0, 30) + '"',
        detail: `scrollWidth=${el.scrollWidth} > clientWidth=${el.clientWidth}`,
      });
    }

    if (vw < 576 && (el.matches('.btn, select, input') && !el.matches('input[type="checkbox"], input[type="hidden"]'))) {
      if (rect.height < 43) {
        issues.push({
          type: 'SMALL_TAP_TARGET',
          el: el.tagName + ' "' + (el.textContent || el.name || '').trim().slice(0, 25) + '"',
          detail: `height=${Math.round(rect.height)}px < 44px`,
        });
      }
    }
  });

  document.querySelectorAll('.toolbar-search, .view-toggle-group').forEach((bar) => {
    const children = Array.from(bar.querySelectorAll('a, button, input, select')).filter(
      (c) => c.getBoundingClientRect().width > 0
    );
    for (let i = 0; i < children.length; i++) {
      for (let j = i + 1; j < children.length; j++) {
        const a = children[i].getBoundingClientRect();
        const b = children[j].getBoundingClientRect();
        const overlapX = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const overlapY = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (overlapX > 2 && overlapY > 2) {
          issues.push({
            type: 'OVERLAPPING_CONTROLS',
            detail: `${children[i].tagName} overlaps ${children[j].tagName}`,
          });
        }
      }
    }
  });

  if (issues.length === 0) {
    console.log(`%c[Layout Audit @ ${vw}px] 0 issues found!`, 'color: #2F6B4A; font-weight: bold;');
  } else {
    console.warn(`[Layout Audit @ ${vw}px] ${issues.length} issue(s) found:`);
    console.table(issues);
  }
  return issues;
})();
