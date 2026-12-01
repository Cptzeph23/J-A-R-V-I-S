import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import type { ApiError } from "../../api/client";
import { newIdempotencyKey } from "../../api/client";
import { followWorkflow, isTerminal } from "../../api/sse";
import type { Approval, Conversation, Message, Page, Workflow, WorkflowSnapshot } from "../../api/types";
import { ApprovalPanel, decisionBody } from "../../components/ApprovalDialog";
import { ErrorNotice } from "../../components/Card";
import { asApiError, useApi, useResource } from "../../hooks/useApi";

interface Sent {
  message: Message;
  workflow: Workflow;
}

const FRIENDLY: Record<string, string> = {
  workflow_active: "Jarvis is still working on your previous message.",
  daily_budget_exceeded: "The daily model budget has been used up. Try again tomorrow.",
  rate_limited: "You are sending too fast. Wait a moment.",
};

function describe(error: ApiError): string {
  return FRIENDLY[error.code] ?? error.message;
}

export function ChatPage() {
  const api = useApi();
  const conversations = useResource<Page<Conversation>>("conversations", (signal) =>
    api.get("/agent/conversations", { query: { limit: 50 }, signal }),
  );
  const [selected, setSelected] = useState<string | null>(null);
  const list = conversations.data?.results ?? [];
  const activeId = selected ?? list[0]?.id ?? null;
  const [error, setError] = useState<ApiError | null>(null);
  const createKey = useRef(newIdempotencyKey());

  const create = (): void => {
    setError(null);
    api
      .post<Conversation>("/agent/conversations", { body: { title: "New chat" }, idempotencyKey: createKey.current })
      .then((c) => {
        createKey.current = newIdempotencyKey();
        setSelected(c.id);
        conversations.reload();
      })
      .catch((e: unknown) => {
        setError(asApiError(e));
      });
  };

  return (
    <main className="chat">
      <aside aria-label="Conversations">
        <button type="button" onClick={create}>
          New chat
        </button>
        <ul className="plain">
          {list.map((c) => (
            <li key={c.id}>
              <button type="button" className={c.id === activeId ? "tab active" : "tab"} aria-current={c.id === activeId} onClick={() => { setSelected(c.id); }}>
                {c.title || "Untitled"}
              </button>
            </li>
          ))}
        </ul>
      </aside>
      <section aria-label="Conversation">
        {error ? <ErrorNotice error={error} /> : null}
        {conversations.error ? <ErrorNotice error={conversations.error} onRetry={conversations.reload} /> : null}
        {activeId ? <Thread key={activeId} conversationId={activeId} /> : <p className="muted">Start a new chat to talk to Jarvis.</p>}
      </section>
    </main>
  );
}

function Thread({ conversationId }: { conversationId: string }) {
  const api = useApi();
  const messages = useResource<Page<Message>>(`messages:${conversationId}`, (signal) =>
    api.get(`/agent/conversations/${conversationId}/messages`, { query: { limit: 100 }, signal }),
  );
  const [text, setText] = useState("");
  const [running, setRunning] = useState<Workflow | null>(null);
  const [snapshot, setSnapshot] = useState<WorkflowSnapshot | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [deciding, setDeciding] = useState(false);
  const [mode, setMode] = useState<"stream" | "polling">("stream");
  const pendingKey = useRef<string | null>(null);
  const reload = messages.reload;
  const workflowId = running?.id ?? null;

  useEffect(() => {
    if (!workflowId) return;
    const controller = new AbortController();
    void followWorkflow(api, workflowId, {
      signal: controller.signal,
      onSnapshot: (s) => {
        setSnapshot(s);
        if (isTerminal(s.workflow.state)) {
          setRunning(null);
          reload();
        }
      },
      onMode: setMode,
    }).then(() => {
      if (!controller.signal.aborted) {
        setRunning(null);
        reload();
      }
    });
    return () => {
      controller.abort();
    };
  }, [api, workflowId, reload]);

  const send = (event: FormEvent): void => {
    event.preventDefault();
    const content = text.trim();
    if (!content) return;
    setError(null);
    // The same key is reused if the person retries after a failure, so a message is never sent twice.
    pendingKey.current ??= newIdempotencyKey();
    api
      .post<Sent>(`/agent/conversations/${conversationId}/messages`, {
        body: { content, source: "text" },
        idempotencyKey: pendingKey.current,
      })
      .then((sent) => {
        pendingKey.current = null;
        setText("");
        setSnapshot(null);
        setRunning(sent.workflow);
        reload();
      })
      .catch((e: unknown) => {
        const err = asApiError(e);
        if (err.status !== 0 && err.status < 500) pendingKey.current = null;
        setError(err);
      });
  };

  const decide = (approval: Approval, decision: "approve" | "reject"): void => {
    setDeciding(true);
    setError(null);
    api
      .post(`/agent/approvals/${approval.id}/decision`, { body: decisionBody(approval, decision) })
      .catch((e: unknown) => {
        setError(asApiError(e));
      })
      .finally(() => {
        setDeciding(false);
      });
  };

  const cancel = (): void => {
    if (!running) return;
    api.post(`/agent/workflows/${running.id}/cancel`).catch((e: unknown) => {
      setError(asApiError(e));
    });
  };

  const ordered = [...(messages.data?.results ?? [])].reverse();
  const workflow = snapshot?.workflow ?? running;
  const steps = snapshot?.workflow.steps ?? [];
  const pending = (snapshot?.approvals ?? []).filter((a) => a.state === "pending");

  return (
    <div className="thread">
      <ol className="messages" aria-label="Messages" aria-live="polite">
        {ordered.map((m) => (
          <li key={m.id} className={`msg ${m.role}`}>
            <span className="who">{m.role === "user" ? "You" : m.role === "assistant" ? "Jarvis" : "Note"}</span>
            {/* Plain text only: model output is never interpreted as HTML. */}
            <p className="text">{m.content}</p>
          </li>
        ))}
      </ol>
      {messages.error ? <ErrorNotice error={messages.error} onRetry={messages.reload} /> : null}
      {running && workflow ? (
        <div className="status" role="status" data-testid="run-status">
          <span>{statusText(workflow.state)}</span>
          {mode === "polling" ? <span className="muted small"> (live updates paused; refreshing)</span> : null}
          <button type="button" className="link" onClick={cancel}>
            Cancel
          </button>
          {workflow.tainted ? <p className="notice warn">This run read outside content (email or invites). Actions will need your careful review.</p> : null}
          {steps.length > 0 ? (
            <ul className="plain small">
              {steps.map((s) => (
                <li key={s.seq}>
                  {s.tool_name.replaceAll("_", " ")}: {s.state.replaceAll("_", " ")}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {pending.map((a) => (
        <ApprovalPanel key={a.id} approval={a} busy={deciding} onDecide={(d) => { decide(a, d); }} />
      ))}
      {error ? <ErrorNotice error={{ message: describe(error), requestId: error.requestId }} /> : null}
      <form onSubmit={send} className="composer" aria-label="Send a message">
        <label className="sr-only" htmlFor="composer-input">
          Message
        </label>
        <textarea id="composer-input" rows={2} maxLength={8000} value={text} onChange={(e) => { setText(e.target.value); }} placeholder="Ask Jarvis..." />
        <button type="submit" disabled={!text.trim() || running !== null}>
          Send
        </button>
      </form>
    </div>
  );
}

function statusText(state: string): string {
  switch (state) {
    case "awaiting_approval":
      return "Waiting for your approval";
    case "awaiting_clarification":
      return "Waiting for your answer";
    case "running":
      return "Working...";
    default:
      return "Thinking...";
  }
}
