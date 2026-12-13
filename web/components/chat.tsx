"use client";

import { useRef, useState } from "react";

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

const CITE = /(\[\d+\])/g;

function Answer({ text, turn }: { text: string; turn: number }) {
  const parts = text.split(CITE);
  return (
    <p className="answer">
      {parts.map((part, i) => {
        const match = part.match(/^\[(\d+)\]$/);
        if (!match) return <span key={i}>{part}</span>;
        const n = match[1];
        return (
          <a key={i} className="cite" href={`#t${turn}e${n}`}>
            {part}
          </a>
        );
      })}
    </p>
  );
}

export function Chat() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const bottom = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);

  async function send() {
    const content = draft.trim();
    if (!content || pending) return;
    const next = [...messages, { role: "user" as const, content }];
    setMessages(next);
    setDraft("");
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
      if (!response.ok) {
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
      requestAnimationFrame(() => bottom.current?.scrollIntoView({ block: "end" }));
    } catch {
      setError("The ask service could not be reached.");
    } finally {
      setPending(false);
      field.current?.focus();
    }
  }

  return (
    <div className="desk">
      <div className="thread">
        {messages.length === 0 && !pending && (
          <p className="empty">Ask a question about the Federal Acquisition Regulation.</p>
        )}
        {messages.map((message, index) =>
          message.role === "user" ? (
            <p key={index} className="question">
              {message.content}
            </p>
          ) : (
            <article key={index} className="reply">
              <Answer text={message.content} turn={index} />
              {message.excerpts && message.excerpts.length > 0 && (
                <ol className="excerpts">
                  {message.excerpts.map((excerpt) => (
                    <li key={excerpt.chunk_id} id={`t${index}e${excerpt.n}`}>
                      <p className="path">
                        <span className="num">{excerpt.n}</span>
                        {excerpt.url ? (
                          <a href={excerpt.url}>{excerpt.header}</a>
                        ) : (
                          excerpt.header
                        )}
                      </p>
                      <p className="passage">{excerpt.text}</p>
                    </li>
                  ))}
                </ol>
              )}
            </article>
          ),
        )}
        {pending && <p className="waiting">Looking through the regulation.</p>}
        {error && <p className="error">{error}</p>}
        <div ref={bottom} />
      </div>
      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        <label className="ask-label" htmlFor="ask">
          Question
        </label>
        <textarea
          id="ask"
          ref={field}
          rows={2}
          value={draft}
          placeholder="What is the micro-purchase threshold?"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void send();
            }
          }}
        />
        <div className="actions">
          <button type="button" className="text" onClick={() => { setMessages([]); setError(""); }} disabled={messages.length === 0 || pending}>
            New question
          </button>
          <button type="submit" disabled={pending || !draft.trim()}>
            Ask
          </button>
        </div>
      </form>
    </div>
  );
}
