/**
 * Server-sent events over fetch (EventSource cannot send an Authorization header).
 *
 * `followWorkflow` shows a workflow's progress. The backend sends a full `snapshot` whenever
 * something changes, `done` once the run is finished, `timeout` after about a minute (the client
 * simply reconnects), and `gone` if the workflow no longer exists. If the stream keeps failing,
 * the follower falls back to polling the ordinary endpoints, so the page still updates.
 */

import type { ApiClient } from "./client";
import { ApiError } from "./client";
import type { Approval, Page, WorkflowDetail, WorkflowSnapshot } from "./types";

export interface SseEvent {
  event: string;
  data: string;
}

export interface SseParser {
  push(chunk: string): void;
}

/** Incremental parser for the text/event-stream format. */
export function createSseParser(onEvent: (event: SseEvent) => void): SseParser {
  let buffer = "";
  let event = "message";
  let data: string[] = [];

  const dispatch = (): void => {
    if (data.length > 0) onEvent({ event, data: data.join("\n") });
    event = "message";
    data = [];
  };

  const line = (text: string): void => {
    if (text === "") return dispatch();
    if (text.startsWith(":")) return; // comment, used as a heartbeat
    const colon = text.indexOf(":");
    const field = colon === -1 ? text : text.slice(0, colon);
    let value = colon === -1 ? "" : text.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
    // `id` and `retry` are not used: reconnects always start from a fresh snapshot.
  };

  return {
    push(chunk: string): void {
      buffer += chunk;
      let match = /\r\n|\n|\r/.exec(buffer);
      while (match) {
        // A lone "\r" at the very end may be the first half of "\r\n": wait for more.
        if (match[0] === "\r" && match.index === buffer.length - 1) return;
        line(buffer.slice(0, match.index));
        buffer = buffer.slice(match.index + match[0].length);
        match = /\r\n|\n|\r/.exec(buffer);
      }
    },
  };
}

export const TERMINAL_STATES: readonly string[] = ["succeeded", "failed", "cancelled", "needs_review"];

export function isTerminal(state: string): boolean {
  return TERMINAL_STATES.includes(state);
}

export interface FollowOptions {
  signal: AbortSignal;
  onSnapshot: (snapshot: WorkflowSnapshot) => void;
  /** Called when the connection is struggling and polling has taken over (or back). */
  onMode?: (mode: "stream" | "polling") => void;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  maxStreamFailures?: number;
  pollMs?: number;
}

export function abortableSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const timer = setTimeout(done, ms);
    function done(): void {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    }
    signal.addEventListener("abort", done);
  });
}

const RECONNECT_MS = 500;

type Outcome = "done" | "reconnect" | "gone";

async function readStream(
  client: ApiClient,
  workflowId: string,
  options: FollowOptions,
): Promise<Outcome> {
  const response = await client.open("GET", `/agent/workflows/${workflowId}/stream`, {
    headers: { Accept: "text/event-stream" },
    signal: options.signal,
  });
  if (!response.body) throw new ApiError(0, "network_error", "The stream has no body.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let outcome: Outcome = "reconnect";
  let finished = false;
  const parser = createSseParser((event) => {
    if (event.event === "snapshot") {
      options.onSnapshot(JSON.parse(event.data) as WorkflowSnapshot);
    } else if (event.event === "done") {
      outcome = "done";
      finished = true;
    } else if (event.event === "gone") {
      outcome = "gone";
      finished = true;
    } else if (event.event === "timeout") {
      outcome = "reconnect";
      finished = true;
    }
  });
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      parser.push(decoder.decode(value, { stream: true }));
      if (finished) break;
    }
  } finally {
    await reader.cancel().catch(() => undefined);
  }
  return outcome;
}

async function pollOnce(client: ApiClient, workflowId: string, signal: AbortSignal): Promise<WorkflowSnapshot> {
  const [workflow, approvals] = await Promise.all([
    client.get<WorkflowDetail>(`/agent/workflows/${workflowId}`, { signal }),
    client.get<Page<Approval>>("/agent/approvals", { query: { state: "pending", limit: 50 }, signal }),
  ]);
  return {
    workflow,
    approvals: approvals.results.filter((a) => a.workflow === workflowId),
    answer: null,
  };
}

/**
 * Resolves when the workflow reaches a final state, disappears, the session ends, or `signal`
 * aborts. Never rejects for transient network trouble.
 */
export async function followWorkflow(client: ApiClient, workflowId: string, options: FollowOptions): Promise<void> {
  const sleep = options.sleep ?? abortableSleep;
  const maxFailures = options.maxStreamFailures ?? 3;
  const pollMs = options.pollMs ?? 3000;
  const { signal } = options;
  let failures = 0;
  let polling = false;

  while (!signal.aborted) {
    try {
      if (polling) {
        const snapshot = await pollOnce(client, workflowId, signal);
        options.onSnapshot(snapshot);
        if (isTerminal(snapshot.workflow.state)) return;
        await sleep(pollMs, signal);
        // Try the stream again every so often; polling is only the fallback.
        polling = false;
        failures = maxFailures - 1;
        options.onMode?.("stream");
        continue;
      }
      const outcome = await readStream(client, workflowId, options);
      failures = 0;
      if (outcome === "done" || outcome === "gone") return;
      await sleep(RECONNECT_MS, signal); // never spin if the server keeps closing the stream
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof ApiError && !error.isNetwork) {
        if (error.status === 404 || error.status === 401 || error.status === 403) return;
        if (error.status === 429) {
          await sleep(5000, signal);
          continue;
        }
      }
      failures += 1;
      if (failures >= maxFailures) {
        polling = true;
        options.onMode?.("polling");
      } else {
        await sleep(Math.min(1000 * 2 ** failures, 8000), signal);
      }
    }
  }
}
