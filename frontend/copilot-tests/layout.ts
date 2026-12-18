import type { Page } from '@playwright/test';

/** Interactive elements that overlap, touch without spacing, or are hidden under another element. */
export async function layoutProblems(page: Page, scope = 'body', minGap = 4): Promise<string[]> {
  return await page.evaluate(([scopeSelector, gap]) => {
    const root = document.querySelector(scopeSelector as string) ?? document.body;
    const selector = 'button, a[href], input:not([type=hidden]), textarea, select, [role=radio], [role=button]';
    // An element scrolled out of a scrolling panel is clipped, not visible: it cannot overlap anything.
    const clipped = (el: Element) => {
      const r = el.getBoundingClientRect();
      for (let parent = el.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
        const overflow = getComputedStyle(parent).overflowY;
        if (overflow !== 'auto' && overflow !== 'scroll' && overflow !== 'hidden') continue;
        const box = parent.getBoundingClientRect();
        if (r.bottom <= box.top || r.top >= box.bottom) return true;
      }
      return false;
    };
    // The part of an element that is actually on screen: a row cut by its scrolling panel only occupies the visible part.
    const shown = (el: Element) => {
      const r = el.getBoundingClientRect();
      let { top, bottom } = r;
      for (let parent = el.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
        const overflow = getComputedStyle(parent).overflowY;
        if (overflow !== 'auto' && overflow !== 'scroll' && overflow !== 'hidden') continue;
        const box = parent.getBoundingClientRect();
        top = Math.max(top, box.top); bottom = Math.min(bottom, box.bottom);
      }
      return { left: r.left, right: r.right, top, bottom };
    };
    const visible = (el: Element) => {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && Number(s.opacity) > 0.05 && !clipped(el);
    };
    const name = (el: Element) => (el.getAttribute('aria-label') || el.textContent || el.tagName).trim().slice(0, 40);
    // Compare elements within the same visual group: a card, the header, the composer or a dialog.
    const groupOf = (el: Element) => el.closest('dialog, header, .cp-card, .cp-composer, [data-layout-group]') ?? root;
    const items = [...root.querySelectorAll(selector)].filter(visible)
      .filter(el => !(el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio') && el.closest('label')))
      .map(el => ({ el, r: shown(el), group: groupOf(el) }));
    const problems: string[] = [];
    for (let i = 0; i < items.length; i++) {
      for (let j = i + 1; j < items.length; j++) {
        const a = items[i], b = items[j];
        if (a.group !== b.group || a.el.contains(b.el) || b.el.contains(a.el)) continue;
        const dx = Math.max(b.r.left - a.r.right, a.r.left - b.r.right);
        const dy = Math.max(b.r.top - a.r.bottom, a.r.top - b.r.bottom);
        if (dx < 0 && dy < 0) problems.push(`overlap: "${name(a.el)}" and "${name(b.el)}"`);
        else if (a.el.tagName === 'BUTTON' && b.el.tagName === 'BUTTON' && dy < 0 && dx < (gap as number))
          problems.push(`no spacing (${Math.round(dx)}px): "${name(a.el)}" and "${name(b.el)}"`);
        else if (a.el.tagName === 'BUTTON' && b.el.tagName === 'BUTTON' && dx < 0 && dy >= 0 && dy < (gap as number))
          problems.push(`no spacing (${Math.round(dy)}px): "${name(a.el)}" and "${name(b.el)}"`);
      }
    }
    return problems;
  }, [scope, minGap] as const);
}

/** Buttons whose centre is covered by another element once scrolled into view. */
export async function hiddenButtons(page: Page, scope = 'body'): Promise<string[]> {
  const buttons = page.locator(`${scope} button:visible`);
  const hidden: string[] = [];
  for (let index = 0; index < await buttons.count(); index++) {
    const button = buttons.nth(index);
    await button.evaluate(el => el.scrollIntoView({ block: 'center', inline: 'center' }));
    const covered = await button.evaluate(el => {
      const r = el.getBoundingClientRect();
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return top !== null && top !== el && !el.contains(top);
    });
    if (covered) hidden.push(((await button.getAttribute('aria-label')) || (await button.innerText())).trim());
  }
  return hidden;
}
