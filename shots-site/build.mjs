/**
 * Puts together the folder Vercel serves, shots-site/deploy: the app from ui/ in
 * its read-only site mode, a service worker that lists its files, the functions,
 * and vercel.json with the headers. Run `npm ci` in ui/ first.
 */
import { createHash } from 'node:crypto';
import { cp, mkdir, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = fileURLToPath(new URL('.', import.meta.url));
const UI = join(HERE, '..', 'ui');
const DEPLOY = join(HERE, 'deploy');
const PUBLIC = join(DEPLOY, 'public');
/** The rest of ui/public belongs to the monitor. */
const USED = ['assets', 'icons', 'index.html', 'manifest.webmanifest'];

function replaceOnce(text, from, to) {
  if (text.split(from).length !== 2) throw new Error(`Expected exactly one ${from}`);
  return text.replace(from, () => to);
}

const sitePage = {
  name: 'shots-site-page',
  transformIndexHtml: {
    order: 'pre',
    handler: (html) =>
      [
        ['/src/main.tsx', '/src/site/main.tsx'],
        ['<title>OpenFlight</title>', '<title>Shots</title>\n    <meta name="robots" content="noindex, nofollow" />'],
        // So the icon is not mistaken for the monitor's.
        ['name="apple-mobile-web-app-title" content="OpenFlight"', 'name="apple-mobile-web-app-title" content="Shots"'],
      ].reduce((page, [from, to]) => replaceOnce(page, from, to), html),
  },
};

async function buildApp() {
  const vite = createRequire(join(UI, 'package.json')).resolve('vite');
  const { build } = await import(pathToFileURL(vite).href);
  await build({
    root: UI,
    configFile: join(UI, 'vite.config.ts'),
    mode: 'site',
    logLevel: 'warn',
    plugins: [sitePage],
    build: { outDir: PUBLIC, emptyOutDir: true },
  });
  const unused = (await readdir(PUBLIC)).filter((name) => !USED.includes(name));
  await Promise.all(unused.map((name) => rm(join(PUBLIC, name), { recursive: true })));
  const manifest = join(PUBLIC, 'manifest.webmanifest');
  // With no start_url an icon opens the address it was added from, sign-in code included.
  const app = JSON.parse(await readFile(manifest, 'utf8'));
  delete app.start_url;
  await writeFile(
    manifest,
    JSON.stringify({
      ...app,
      name: 'OpenFlight shots',
      short_name: 'Shots',
      description: 'Past golf shots',
    })
  );
}

async function writeServiceWorker() {
  const entries = await readdir(PUBLIC, {
    recursive: true,
    withFileTypes: true,
  });
  const paths = entries
    .filter((entry) => entry.isFile())
    .map((entry) => join(entry.parentPath, entry.name))
    .sort();
  const hash = createHash('sha256');
  for (const path of paths) hash.update(await readFile(path));
  const files = paths.map((path) => `/${path.slice(PUBLIC.length + 1).replaceAll('\\', '/')}`);
  const names = files.map((file) => (file === '/index.html' ? '/' : file));
  const worker = await readFile(join(HERE, 'sw.js'), 'utf8');
  await writeFile(
    join(PUBLIC, 'sw.js'),
    replaceOnce(
      replaceOnce(worker, '__VERSION__', JSON.stringify(hash.digest('hex').slice(0, 16))),
      '__FILES__',
      JSON.stringify(names)
    )
  );
}

/** Scripts from this site only, plus the one in the page that sets the theme before it is drawn. */
async function contentPolicy() {
  const page = await readFile(join(PUBLIC, 'index.html'), 'utf8');
  const inline = [...page.matchAll(/<script>([^]*?)<\/script>/g)].map(
    ([, code]) => `'sha256-${createHash('sha256').update(code).digest('base64')}'`
  );
  return [
    "default-src 'none'",
    `script-src 'self' ${inline.join(' ')}`.trim(),
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "manifest-src 'self'",
    "worker-src 'self'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
  ].join('; ');
}

async function writeSettings() {
  const everywhere = {
    'Content-Security-Policy': await contentPolicy(),
    'Cross-Origin-Opener-Policy': 'same-origin',
    'Cross-Origin-Resource-Policy': 'same-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
    'Referrer-Policy': 'no-referrer',
    'Strict-Transport-Security': 'max-age=63072000',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'X-Robots-Tag': 'noindex, nofollow',
  };
  const list = (headers) => Object.entries(headers).map(([key, value]) => ({ key, value }));
  const settings = {
    $schema: 'https://openapi.vercel.sh/vercel.json',
    framework: null,
    buildCommand: '',
    outputDirectory: 'public',
    functions: { 'api/*.js': { maxDuration: 15 } },
    headers: [
      { source: '/(.*)', headers: list(everywhere) },
      {
        source: '/assets/(.*)',
        headers: list({
          'Cache-Control': 'public, max-age=31536000, immutable',
        }),
      },
    ],
  };
  await writeFile(join(DEPLOY, 'vercel.json'), `${JSON.stringify(settings, null, 2)}\n`);
}

await rm(DEPLOY, { recursive: true, force: true });
await mkdir(PUBLIC, { recursive: true });
await buildApp();
await writeServiceWorker();
await writeSettings();
for (const part of ['api', 'server', 'package.json']) {
  await cp(join(HERE, part), join(DEPLOY, part), { recursive: true });
}
console.log(`Ready to deploy: ${DEPLOY}`);
