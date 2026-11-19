// SPIKE ONLY: wraps Next's standalone server to set long request timeouts and check raw paths.
import http from "node:http";

const RAW_BAD = /(\.\.|%2e|%2f|%5c|%00|\\)/i;
const original = http.createServer;
http.createServer = function patched(...args) {
  const i = args.findIndex((a) => typeof a === "function");
  if (i >= 0) {
    const handler = args[i];
    args[i] = function guarded(req, res) {
      if (req.url && req.url.startsWith("/api/") && RAW_BAD.test(req.url)) {
        res.writeHead(400, { "content-type": "application/json" });
        res.end('{"error":{"code":"invalid_path"}}');
        return;
      }
      return handler.call(this, req, res);
    };
  }
  const server = original.apply(this, args);
  server.requestTimeout = 2 * 60 * 60 * 1000;
  server.headersTimeout = 60 * 1000;
  return server;
};

await import("./server.js");
