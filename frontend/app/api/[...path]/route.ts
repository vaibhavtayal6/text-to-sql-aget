/**
 * Same-origin proxy: the browser calls /api/... on THIS server, which forwards to the
 * FastAPI backend (BACKEND_URL, read at runtime, so one Docker image works anywhere).
 *
 * Why not call the backend directly from the browser?
 *  - the session cookie stays first-party (httpOnly, SameSite=Lax): no CORS, no third-party cookies;
 *  - the backend address never appears in the browser and can stay on a private network.
 * Bodies are streamed both ways: uploads go up as a stream, and the agent's
 * Server-Sent Events come down step by step without being buffered.
 */
import type { NextRequest } from "next/server";

const BACKEND = process.env.BACKEND_URL ?? "http://localhost:8001";
// Hop-by-hop headers belong to one connection and must not be forwarded.
const DROP_REQUEST = ["host", "connection", "content-length", "transfer-encoding", "keep-alive"];
const DROP_RESPONSE = ["content-encoding", "content-length", "transfer-encoding", "connection", "keep-alive"];

async function forward(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  const url = `${BACKEND}/api/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`;
  const headers = new Headers(request.headers);
  DROP_REQUEST.forEach((h) => headers.delete(h));
  const hasBody = !["GET", "HEAD"].includes(request.method);
  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      // @ts-expect-error -- Node fetch needs duplex to stream a request body
      duplex: hasBody ? "half" : undefined,
      redirect: "manual",
      cache: "no-store",
    });
  } catch {
    return Response.json({ detail: `The backend is not reachable at ${BACKEND}. Is it running?` }, { status: 502 });
  }
  // Every response from our API carries this header. Without it, some OTHER server is
  // listening on BACKEND_URL (e.g. another project on port 8000): say so plainly
  // instead of passing on its HTML error page.
  if (upstream.headers.get("x-t2s-api") !== "1") {
    return Response.json(
      { detail: `Another service answered at ${BACKEND}, not the SQL agent API. Start the backend and point BACKEND_URL at it.` },
      { status: 502 },
    );
  }
  const out = new Headers(upstream.headers);
  DROP_RESPONSE.forEach((h) => out.delete(h));
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export { forward as DELETE, forward as GET, forward as PATCH, forward as POST, forward as PUT };
