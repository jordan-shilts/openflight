/**
 * Stands in for Vercel in ui/tests/site: serves shots-site/deploy with the
 * headers of its vercel.json and runs the real handlers over a file in memory.
 * Its secrets come from the environment and are for tests only.
 */
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHandlers } from '../server/handlers.js';

const DEPLOY = fileURLToPath(new URL('../deploy', import.meta.url));
const PORT = Number(process.env.PORT ?? 8095);
const TYPES = {
  '.css': 'text/css',
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.webmanifest': 'application/manifest+json',
};

let kept = null;
const used = new Set();
const store = {
  read: async () => kept,
  write: async (bytes) => void (kept = bytes),
  useOnce: async (name) => !used.has(name) && Boolean(used.add(name)),
};
const { signIn, signOut, code, history, upload } = createHandlers({ store });
const API = {
  'POST /api/session': signIn,
  'DELETE /api/session': signOut,
  'POST /api/code': code,
  'GET /api/history': history,
  'PUT /api/upload': upload,
};

const { headers: rules } = JSON.parse(await readFile(join(DEPLOY, 'vercel.json'), 'utf8'));
const headersFor = (path) =>
  rules.filter(({ source }) => new RegExp(`^${source}$`).test(path)).flatMap(({ headers }) => headers);

async function answer(request) {
  const { pathname } = new URL(request.url);
  if (pathname.startsWith('/api/')) {
    return (await API[`${request.method} ${pathname}`]?.(request)) ?? new Response(null, { status: 405 });
  }
  const file = pathname === '/' ? 'index.html' : normalize(pathname);
  try {
    return new Response(await readFile(join(DEPLOY, 'public', file)), {
      headers: {
        'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream',
        'Cache-Control': 'public, max-age=0, must-revalidate',
      },
    });
  } catch {
    return new Response('Not found', { status: 404 });
  }
}

createServer(async (incoming, outgoing) => {
  const chunks = [];
  for await (const chunk of incoming) chunks.push(chunk);
  const url = `http://localhost:${PORT}${incoming.url}`;
  const response = await answer(
    new Request(url, {
      method: incoming.method,
      headers: incoming.headers,
      body: ['GET', 'HEAD'].includes(incoming.method) ? undefined : Buffer.concat(chunks),
    })
  );
  outgoing.statusCode = response.status;
  for (const { key, value } of headersFor(new URL(url).pathname)) outgoing.setHeader(key, value);
  response.headers.forEach((value, key) => outgoing.setHeader(key, value));
  outgoing.end(Buffer.from(await response.arrayBuffer()));
}).listen(PORT, '127.0.0.1');
