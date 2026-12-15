import { expect, test, type Locator, type Page } from '@playwright/test';
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

// Element screenshots must match in size, so one pixel of sub-pixel text rounding (fonts,
// fractional line heights) used to fail CI. This compares the element at the baseline's own
// integer size, but only while the element is within HEIGHT_TOLERANCE of that size: a real layout
// change (a wrapped line, a new row) is far larger and still fails, with the sizes in the message.
const HEIGHT_TOLERANCE = 3;
const WIDTH_TOLERANCE = 1;
const DIR = join(fileURLToPath(new URL('.', import.meta.url)), 'screenshots');

function pngSize(file: string): [number, number] {
  const header = readFileSync(file);
  return [header.readUInt32BE(16), header.readUInt32BE(20)];
}

export async function expectStableShot(page: Page, target: Locator, file: string) {
  const updating = test.info().config.updateSnapshots === 'all';
  await target.scrollIntoViewIfNeeded();
  const first = await target.boundingBox();
  if (!first) throw new Error(`${file}: element is not visible`);
  const known = existsSync(join(DIR, file)) && !updating;
  const [width, height] = known ? pngSize(join(DIR, file)) : [Math.round(first.width), Math.round(first.height)];
  expect(
    Math.abs(first.height - height) <= HEIGHT_TOLERANCE && Math.abs(first.width - width) <= WIDTH_TOLERANCE,
    `${file}: expected about ${width}x${height}, the element is ${first.width.toFixed(1)}x${first.height.toFixed(1)}`,
  ).toBe(true);
  const original = page.viewportSize()!;
  // Fit the element in the viewport so a clip is possible, then restore it.
  await page.setViewportSize({ width: original.width, height: Math.max(original.height, height + 80) });
  try {
    await target.evaluate(element => element.scrollIntoView({ block: 'start' }));
    // Snap the element to whole pixels (the CSS `translate` property is separate from any `transform`),
    // so text is rasterised the same way whatever fraction the content above it happens to add up to.
    await target.evaluate(element => {
      const rect = element.getBoundingClientRect();
      (element as HTMLElement).style.translate = `${Math.round(rect.x) - rect.x}px ${Math.round(rect.y) - rect.y}px`;
    });
    const box = (await target.boundingBox())!;
    await expect(page).toHaveScreenshot(file, {
      clip: { x: Math.round(box.x), y: Math.round(box.y), width, height },
      // Up to HEIGHT_TOLERANCE rows of the card's border can fall outside the baseline's size: about 3 rows of 170.
      maxDiffPixelRatio: 0.03,
    });
  } finally {
    await target.evaluate(element => { (element as HTMLElement).style.translate = ''; });
    await page.setViewportSize(original);
  }
}
