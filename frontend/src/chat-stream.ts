export type ChatUpdate =
  | { kind: 'progress' | 'text' | 'welcome'; text: string };

export async function readChatReply<T>(response: Response, update: (event: ChatUpdate) => void): Promise<T> {
  if (!response.headers.get('Content-Type')?.includes('text/event-stream')) return await response.json() as T;
  const reader = response.body?.getReader();
  if (!reader) throw new Error('The assistant reply was interrupted.');
  const decoder = new TextDecoder();
  let buffer = '';
  let reply: T | undefined;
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
        if (kind === 'reply') reply = data as T;
        if (kind === 'error') {
          const status = (data as { status?: number } | null)?.status;
          throw new Error(status === 404 ? 'That order or conversation is no longer available.' :
            'The assistant could not finish. Please try again.');
        }
        if ((kind === 'progress' || kind === 'text' || kind === 'welcome') && typeof data === 'string') {
          update({ kind, text: data });
        }
      }
    }
    if (reply === undefined) throw new Error('The assistant reply was interrupted.');
    return reply;
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
