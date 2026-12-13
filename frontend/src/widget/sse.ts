/** Server-sent events over fetch (POST with a JSON body and an Authorization header, which EventSource cannot do). */

export interface StreamEvent {
  type: string;
  [key: string]: unknown;
}

export class HttpError extends Error {
  constructor(public status: number, public code: string, message: string, public retryAfter = 0) {
    super(message);
  }
}

/** Parse complete events out of a buffer; returns the events and the unconsumed tail. */
export function parseChunk(buffer: string): [StreamEvent[], string] {
  const events: StreamEvent[] = [];
  const parts = buffer.replace(/\r\n/g, "\n").split("\n\n");
  const tail = parts.pop() ?? "";
  for (const part of parts) {
    const data = part
      .split("\n")
      .filter((l) => l.startsWith("data:"))
      .map((l) => l.slice(5).replace(/^ /, ""))
      .join("\n");
    if (!data) continue;
    try {
      events.push(JSON.parse(data));
    } catch {
      /* ignore a malformed event rather than breaking the conversation */
    }
  }
  return [events, tail];
}

export async function readError(res: Response): Promise<HttpError> {
  let code = "http_error";
  let message = "";
  try {
    const body = await res.json();
    code = body?.error?.code || code;
    message = body?.error?.message || "";
  } catch {
    /* not JSON */
  }
  return new HttpError(res.status, code, message, Number(res.headers.get("retry-after") || 0));
}

export async function stream(url: string, init: RequestInit, onEvent: (ev: StreamEvent) => void): Promise<void> {
  const res = await fetch(url, init);
  if (!res.ok) throw await readError(res);
  if (!res.body) throw new HttpError(0, "no_body", "");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const [events, tail] = parseChunk(buffer);
    buffer = tail;
    events.forEach(onEvent);
  }
  const [events] = parseChunk(buffer + "\n\n");
  events.forEach(onEvent);
}
