/**
 * Makes the sign-in key and the cookie secret:
 *
 *     node shots-site/make-keys.mjs https://<the website>
 *
 * Writes them to shots-site/secrets, readable by you alone and ignored by git,
 * and prints none of them. Making them again signs every device out.
 */
import { createHash, randomBytes } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const site = process.argv[2] ?? '';
if (!/^https:\/\/[^/#?\s]+\/?$/.test(site)) {
  console.error('Usage: node shots-site/make-keys.mjs https://<the website>');
  process.exit(1);
}

const secret = () => randomBytes(32).toString('base64url');
const folder = fileURLToPath(new URL('./secrets', import.meta.url));
const key = secret();
const write = (name, text) => writeFile(join(folder, name), text, { mode: 0o600, flag: 'wx' });

await mkdir(folder, { recursive: true, mode: 0o700 });
try {
  await write('sign-in-link.txt', `${site.replace(/\/$/, '')}/#key=${key}\n`);
  await write(
    'environment.json',
    `${JSON.stringify({ SITE_KEY_SHA256: createHash('sha256').update(key).digest('hex'), COOKIE_SECRET: secret() }, null, 2)}\n`
  );
} catch (error) {
  if (error.code !== 'EEXIST') throw error;
  console.error(`There are keys in ${folder} already. Delete them first to make new ones.`);
  process.exit(1);
}
console.log(`Written to ${folder}:
  sign-in-link.txt   open it once on each phone or computer
  environment.json   two of the settings Vercel needs`);
