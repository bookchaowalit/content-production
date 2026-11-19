// SPIKE ONLY (spike/video-studio-proxy, not merged): streaming same-origin proxy.
import http from "node:http";
import { Readable } from "node:stream";

export const dynamic = "force-dynamic";

const UPSTREAM = new URL(process.env.VIDEO_POSTPRODUCTION_API_INTERNAL_URL ?? "http://127.0.0.1:8000");
const SEGMENT = /^[A-Za-z0-9_.-]+$/;
const FORWARD_REQ = ["content-type", "content-length", "range", "if-range", "if-none-match", "accept"];
const FORWARD_RES = ["content-type", "content-length", "content-range", "accept-ranges", "content-disposition", "etag", "retry-after", "x-request-id"];

async function proxy(request: Request, ctx: { params: Promise<{ path: string[] }> }): Promise<Response> {
  const { path } = await ctx.params;
  if (path.some((s) => s === "." || s === ".." || !SEGMENT.test(s))) {
    return Response.json({ error: { code: "invalid_path" } }, { status: 400 });
  }
  const incoming = new URL(request.url);
  const target = "/api/v1/" + path.map(encodeURIComponent).join("/") + (incoming.search ? "?" + new URLSearchParams(incoming.search).toString() : "");
  const headers: Record<string, string> = {};
  for (const name of FORWARD_REQ) {
    const v = request.headers.get(name);
    if (v !== null) headers[name] = v;
  }
  const token = process.env.VIDEO_EDITOR_API_TOKEN;
  if (token) headers["authorization"] = `Bearer ${token}`;
  const isHead = request.method === "HEAD";
  const method = isHead ? "GET" : request.method;

  return await new Promise<Response>((resolve) => {
    const upstream = http.request(
      { host: UPSTREAM.hostname, port: UPSTREAM.port || 80, path: target, method, headers, timeout: 2 * 60 * 60 * 1000 },
      (res) => {
        const out = new Headers();
        for (const name of FORWARD_RES) {
          const v = res.headers[name];
          if (typeof v === "string") out.set(name, v);
        }
        out.set("cache-control", "private, no-store");
        out.set("x-content-type-options", "nosniff");
        if (isHead) {
          res.destroy();
          resolve(new Response(null, { status: res.statusCode ?? 502, headers: out }));
          return;
        }
        resolve(new Response(Readable.toWeb(res) as ReadableStream, { status: res.statusCode ?? 502, headers: out }));
      },
    );
    upstream.on("error", () => resolve(Response.json({ error: { code: "upstream_unavailable" } }, { status: 502 })));
    if (request.body && !isHead && method !== "GET") {
      Readable.fromWeb(request.body as import("node:stream/web").ReadableStream).pipe(upstream);
    } else {
      upstream.end();
    }
  });
}

export const GET = proxy;
export const HEAD = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
