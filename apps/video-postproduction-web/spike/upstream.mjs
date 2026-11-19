// SPIKE ONLY: fake API. POST counts bytes; GET /api/v1/renders/x/stream serves a file with Range.
import http from "node:http";
import fs from "node:fs";

const FILE = process.env.SPIKE_FILE ?? "/data/sample.bin";
const server = http
  .createServer((req, res) => {
    if (req.method === "POST" || req.method === "PUT") {
      let bytes = 0;
      const start = Date.now();
      req.on("data", (c) => (bytes += c.length));
      req.on("end", () => {
        const body = JSON.stringify({
          url: req.url,
          content_length: req.headers["content-length"] ?? null,
          transfer_encoding: req.headers["transfer-encoding"] ?? null,
          authorization: req.headers.authorization ? "present" : "absent",
          bytes,
          seconds: (Date.now() - start) / 1000,
        });
        console.log(body);
        res.writeHead(201, { "content-type": "application/json", "x-request-id": "spike" });
        res.end(body);
      });
      return;
    }
    if (req.url.startsWith("/api/v1/renders/")) {
      const size = fs.statSync(FILE).size;
      const m = /bytes=(\d+)-(\d*)/.exec(req.headers.range ?? "");
      if (m) {
        const a = Number(m[1]);
        const b = m[2] ? Number(m[2]) : size - 1;
        res.writeHead(206, { "content-type": "video/mp4", "content-range": `bytes ${a}-${b}/${size}`, "accept-ranges": "bytes", "content-length": String(b - a + 1), "content-disposition": "inline" });
        fs.createReadStream(FILE, { start: a, end: b }).pipe(res);
      } else {
        res.writeHead(200, { "content-type": "video/mp4", "accept-ranges": "bytes", "content-length": String(size), "content-disposition": "inline" });
        fs.createReadStream(FILE).pipe(res);
      }
      return;
    }
    console.log(JSON.stringify({ url: req.url }));
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ url: req.url }));
  })
  ;
server.requestTimeout = 0; // uvicorn has no body timeout; do not let the fake API cut the test
server.listen(8000, "0.0.0.0");
