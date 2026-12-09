export type ActivityStep = { who: string; what: string; meta: string | null; state: 'done' | 'running' | 'waiting' };
export type ChatUpdate =
  | { kind: 'progress' | 'text' | 'welcome'; text: string }
  | { kind: 'activity'; step: ActivityStep };

export async function readChatReply<T>(response: Response, update: (event: ChatUpdate) => void): Promise<T> {
  if (!response.headers.get('Content-Type')?.includes('text/event-stream')) return await response.json() as T;
  const reader = response.body?.getReader();
  if (!reader) throw new Error('The assistant reply was interrupted.');
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const frame = await reader.read();
      if (frame.done) break;
      buffer += decoder.decode(frame.value, { stream: true });
      if (buffer.length > 512_000) break;
      let next: number;
      while ((next = buffer.indexOf('\n\n')) >= 0) {
        const event = buffer.slice(0, next);
        buffer = buffer.slice(next + 2);
        const match = /^event: (\w+)\ndata: (.*)$/.exec(event);
        if (!match) continue;
        const [, kind, raw] = match;
        const data: unknown = JSON.parse(raw);
        if (kind === 'reply') return data as T;
        if (kind === 'error') {
          const status = (data as { status?: number } | null)?.status;
          throw new Error(status === 404 ? 'That order or conversation is no longer available.' :
            'The assistant could not finish. Please try again.');
        }
        if ((kind === 'progress' || kind === 'text' || kind === 'welcome') && typeof data === 'string') {
          update({ kind, text: data });
        } else if (kind === 'activity' && data && typeof data === 'object') {
          update({ kind, step: data as ActivityStep });
        }
      }
    }
    throw new Error('The assistant reply was interrupted.');
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
