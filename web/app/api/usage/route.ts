import { auth } from "@clerk/nextjs/server";
import { connection } from "next/server";

export async function GET() {
  await connection();
  const { userId } = await auth();
  if (!userId) {
    return Response.json({ error: "Sign in to ask." }, { status: 401 });
  }

  const backend = process.env.BACKEND_URL;
  const secret = process.env.ASK_SECRET;
  if (!backend || !secret) {
    return Response.json({ error: "The ask service is not configured." }, { status: 500 });
  }

  let upstream: Response;
  try {
    upstream = await fetch(new URL("/usage", backend), {
      headers: {
        authorization: `Bearer ${secret}`,
        "x-far-user": userId,
      },
      cache: "no-store",
    });
  } catch {
    return Response.json({ error: "The ask service could not be reached." }, { status: 502 });
  }

  const text = await upstream.text();
  return new Response(text, {
    status: upstream.status,
    headers: {
      "content-type": upstream.headers.get("content-type") ?? "application/json",
      "cache-control": "no-store",
    },
  });
}
