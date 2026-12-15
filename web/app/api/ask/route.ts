import { auth } from "@clerk/nextjs/server";

type Incoming = { role?: unknown; content?: unknown };

export async function POST(request: Request) {
  const { userId } = await auth();
  if (!userId) {
    return Response.json({ error: "Sign in to ask." }, { status: 401 });
  }

  const backend = process.env.BACKEND_URL;
  const secret = process.env.ASK_SECRET;
  if (!backend || !secret) {
    return Response.json({ error: "The ask service is not configured." }, { status: 500 });
  }

  let body: { messages?: Incoming[] };
  try {
    body = await request.json();
  } catch {
    return Response.json({ error: "The message list is not valid." }, { status: 400 });
  }

  const messages = (body.messages ?? []).map((message) => ({
    role: message.role,
    content: message.content,
  }));

  let upstream: Response;
  try {
    upstream = await fetch(new URL("/ask", backend), {
      method: "POST",
      headers: {
        "content-type": "application/json",
        authorization: `Bearer ${secret}`,
        "x-far-user": userId,
      },
      body: JSON.stringify({ messages }),
    });
  } catch {
    return Response.json({ error: "The ask service could not be reached." }, { status: 502 });
  }

  const text = await upstream.text();
  return new Response(text, {
    status: upstream.status,
    headers: { "content-type": upstream.headers.get("content-type") ?? "application/json" },
  });
}
