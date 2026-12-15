"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { HowItWorks } from "@/components/how";

type Excerpt = {
  n: number;
  chunk_id: string;
  header: string;
  section_number: string;
  text: string;
  url: string;
};

type Message = {
  role: "user" | "assistant";
  content: string;
  excerpts?: Excerpt[];
  refused?: boolean;
};

type Usage = { tokens: number; limit: number };

function usageOf(payload: { tokens?: unknown; limit?: unknown }): Usage | null {
  if (typeof payload.tokens !== "number" || typeof payload.limit !== "number" || payload.limit < 1) return null;
  return { tokens: payload.tokens, limit: payload.limit };
}

function countOf(value: number) {
  return value.toLocaleString("en-US");
}

function percentOf(usage: Usage) {
  const share = Math.min(100, (usage.tokens / usage.limit) * 100);
  if (usage.tokens > 0 && share < 1) return "<1%";
  return `${Math.round(share)}%`;
}

const CITE = /(\[\d+\])/g;

const STARTERS = [
  "Tell me the basics of the FAR",
  "What is the micro-purchase threshold?",
  "What is the simplified acquisition threshold?",
  "When must 52.215-19 be inserted?",
  "What is the difference between sealed bidding and negotiation?",
  "When does the Buy American statute apply?",
];

function Answer({ text, turn, onCite }: { text: string; turn: number; onCite: (turn: number, n: string) => void }) {
  const parts = text.split(CITE);
  return (
    <p className="answer">
      {parts.map((part, i) => {
        const match = part.match(/^\[(\d+)\]$/);
        if (!match) return <span key={i}>{part}</span>;
        const n = match[1];
        return (
          <a
            key={i}
            className="cite"
            href={`#t${turn}e${n}`}
            onClick={(event) => {
              event.preventDefault();
              onCite(turn, n);
            }}
          >
            {n}
          </a>
        );
      })}
    </p>
  );
}

export function Chat({ account }: { account: ReactNode }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [usage, setUsage] = useState<Usage | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const sources = useRef<Record<number, HTMLDetailsElement | null>>({});

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages, pending, error]);

  useEffect(() => {
    let gone = false;
    fetch("/api/usage", { cache: "no-store" })
      .then((response) => response.json())
      .then((payload) => {
        const next = usageOf(payload);
        if (!gone && next) setUsage(next);
      })
      .catch(() => {});
    return () => {
      gone = true;
    };
  }, []);

  function resize(element: HTMLTextAreaElement) {
    element.style.height = "0px";
    element.style.height = `${Math.min(element.scrollHeight, 160)}px`;
  }

  function showSource(turn: number, n: string) {
    const panel = sources.current[turn];
    if (panel) panel.open = true;
    requestAnimationFrame(() => {
      document.getElementById(`t${turn}e${n}`)?.scrollIntoView({ block: "nearest" });
    });
  }

  async function send(text?: string) {
    const content = (text ?? draft).trim();
    if (!content || pending) return;
    const next = [...messages, { role: "user" as const, content }];
    setMessages(next);
    setDraft("");
    if (field.current) {
      field.current.style.removeProperty("height");
    }
    setError("");
    setPending(true);
    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          messages: next.map((message) => ({ role: message.role, content: message.content })),
        }),
      });
      const payload = await response.json().catch(() => ({}));
      const recorded = usageOf(payload);
      if (recorded) setUsage(recorded);
      if (!response.ok) {
        setMessages(messages);
        setDraft(content);
        setError(typeof payload.detail === "string" ? payload.detail : payload.error || "The question did not go through.");
        return;
      }
      setMessages([
        ...next,
        {
          role: "assistant",
          content: payload.answer || "",
          excerpts: payload.excerpts || [],
          refused: payload.refused,
        },
      ]);
    } catch {
      setMessages(messages);
      setDraft(content);
      setError("The ask service could not be reached.");
    } finally {
      setPending(false);
      field.current?.focus();
    }
  }

  const ready = draft.trim().length > 0 && !pending;

  return (
    <div className="shell">
      <header className="bar">
        <p className="brand">
          <img src="/farcompass.svg" alt="" width={28} height={28} />
          FARCompass
        </p>
        {usage ? (
          <p
            className="usage"
            tabIndex={0}
            aria-describedby="usage-note"
            aria-label={`${countOf(usage.tokens)} of ${countOf(usage.limit)} tokens today, ${percentOf(usage)}`}
          >
            <span className="meter" aria-hidden="true">
              <span className={usage.tokens > 0 ? "on" : ""} style={{ width: `${Math.min(100, (usage.tokens / usage.limit) * 100)}%` }} />
            </span>
            <span>{countOf(usage.tokens)} of {countOf(usage.limit)}</span>
            <span className="usage-pct">{percentOf(usage)}</span>
            <span className="usage-note" id="usage-note" role="tooltip">
              Tokens since midnight UTC. Each new question adds the router call and the answer call, counting tokens in plus tokens out. A cached reply is kept and not added. The percentage is this total divided by the daily cap.
            </span>
          </p>
        ) : (
          <span className="usage-spacer" />
        )}
        <button
          type="button"
          className="new-chat"
          onClick={() => {
            setMessages([]);
            setError("");
            field.current?.focus();
          }}
          disabled={messages.length === 0 || pending}
        >
          New chat
        </button>
        {account}
      </header>
      <div className="thread">
        {messages.length === 0 && !pending ? (
          <div className="empty">
            <img className="empty-mark" src="/farcompass.svg" alt="" width={72} height={72} />
            <p className="empty-title">FARCompass</p>
            <p className="empty-line">Navigate complex federal acquisition regulations with AI.</p>
            <HowItWorks />
            <div className="starters">
              {STARTERS.map((starter) => (
                <button key={starter} type="button" className="starter" onClick={() => void send(starter)}>
                  {starter}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        {messages.map((message, index) =>
          message.role === "user" ? (
            <p key={index} className="question">
              {message.content}
            </p>
          ) : (
            <article key={index} className="reply">
              <Answer text={message.content} turn={index} onCite={showSource} />
              {message.excerpts && message.excerpts.length > 0 ? (
                <details className="sources" ref={(node) => { sources.current[index] = node; }}>
                  <summary>
                    {message.excerpts.length === 1 ? "1 source" : `${message.excerpts.length} sources`}
                  </summary>
                  <ol className="excerpts">
                    {message.excerpts.map((excerpt) => (
                      <li key={excerpt.chunk_id} id={`t${index}e${excerpt.n}`}>
                        <p className="path">
                          <span className="num">{excerpt.n}</span>
                          {excerpt.url ? <a href={excerpt.url}>{excerpt.header}</a> : excerpt.header}
                        </p>
                        <p className="passage">{excerpt.text}</p>
                      </li>
                    ))}
                  </ol>
                </details>
              ) : null}
            </article>
          ),
        )}
        {pending ? (
          <p className="waiting" aria-live="polite">
            <span className="dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            Looking through the regulation.
          </p>
        ) : null}
        {error ? <p className="error">{error}</p> : null}
        <div ref={bottom} />
      </div>
      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        <div className="box">
          <label className="ask-label" htmlFor="ask">
            Message
          </label>
          <textarea
            id="ask"
            ref={field}
            rows={1}
            value={draft}
            placeholder="Ask about the FAR"
            onChange={(event) => {
              setDraft(event.target.value);
              resize(event.target);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void send();
              }
            }}
          />
          <button type="submit" className="send" disabled={!ready} aria-label="Send">
            <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
              <path d="M9 14V4M9 4L4.5 8.5M9 4l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>
      </form>
    </div>
  );
}
