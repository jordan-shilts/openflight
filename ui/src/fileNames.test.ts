import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';

it('has no two files a Mac would mix up: same folder and name but for case', () => {
  const paths = readdirSync(import.meta.dirname, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile() && /\.[jt]sx?$/.test(entry.name))
    .map((entry) => join(entry.parentPath, entry.name).replace(/\.[jt]sx?$/, ''));
  const seen = new Map<string, string>();
  const clashes = paths.filter((path) => {
    const other = seen.get(path.toLowerCase());
    seen.set(path.toLowerCase(), path);
    return other !== undefined && other !== path;
  });
  expect(clashes).toEqual([]);
});
