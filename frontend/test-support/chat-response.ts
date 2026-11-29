import type { Page, Response } from '@playwright/test';

type ObservedWindow = Window & { chatResponses?: Record<string, Promise<string>> };

// DevTools does not expose the response body for an event stream. Clone it
// inside the page instead, leaving the application's own reader untouched.
export async function observeChatResponses(page: Page) {
  await page.evaluate(() => {
    const app = window as ObservedWindow;
    if (app.chatResponses) return;
    const captured: NonNullable<ObservedWindow['chatResponses']> = {};
    app.chatResponses = captured;
    const fetchReply = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const response = await fetchReply(input, init);
      if (typeof input === 'string' && input.endsWith('/messages') &&
          typeof init?.body === 'string' && response.headers.get('content-type')?.includes('text/event-stream')) {
        const id = JSON.parse(init.body).request_id;
        captured[id] = response.clone().text().catch(() => '');
      }
      return response;
    };
  });
}

export async function chatResponse(page: Page, response: Response) {
  if (!response.headers()['content-type']?.includes('text/event-stream')) return response.json();
  const id = response.request().postDataJSON().request_id;
  const body = await page.evaluate(async id => {
    const captured = (window as ObservedWindow).chatResponses;
    for (let attempt = 0; !captured?.[id] && attempt < 200; attempt++) {
      await new Promise(resolve => setTimeout(resolve, 10));
    }
    if (!captured?.[id]) throw new Error('Chat response was not observed');
    const result = await captured[id];
    delete captured[id];
    return result;
  }, id);
  const event = body.split('\n\n').find(frame => frame.startsWith('event: reply\ndata: '));
  if (!event) throw new Error('Chat did not send a final reply');
  return JSON.parse(event.slice('event: reply\ndata: '.length));
}
