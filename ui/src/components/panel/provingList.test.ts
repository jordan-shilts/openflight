import { describe, expect, it } from 'vitest';
import rawList from '../../data/provingRun.json';
import { listProblems, localText, MAX_LINE_CHARS } from './provingList';

const text = { en: 'Full 7-iron' };
const step = { id: 'seven', count: 3, expect: 'shot', do: text, check: text };
const list = (changes: object = {}) => ({ version: 'v1', title: { en: 'Run' }, steps: [step], ...changes });

describe('data/provingRun.json', () => {
  it('is a valid shot list', () => {
    // A failure prints what to change in the file.
    expect(listProblems(rawList)).toEqual([]);
  });
});

describe('checking a shot list', () => {
  it('accepts the smallest list', () => {
    expect(listProblems(list())).toEqual([]);
  });

  it.each([
    ['a list that is not one', [], 'The list must be an object'],
    ['a missing version', list({ version: ' ' }), 'needs a version'],
    ['a missing title', list({ title: undefined }), 'title needs an English text'],
    ['no steps', list({ steps: [] }), 'at least one step'],
    ['a step without an id', list({ steps: [{ ...step, id: '' }] }), 'Step 1 needs an id'],
    ['a repeated id', list({ steps: [step, step] }), 'Two steps have the id "seven"'],
    ['a count of 0', list({ steps: [{ ...step, count: 0 }] }), 'Step "seven" needs a count from 1 to 50, not 0'],
    ['a count in words', list({ steps: [{ ...step, count: '3' }] }), 'not "3"'],
    [
      'an unknown expectation',
      list({ steps: [{ ...step, expect: 'miss' }] }),
      '"shot", "nothing" or "check", not "miss"',
    ],
    ['an unknown club', list({ steps: [{ ...step, club: '5w' }] }), 'unknown club "5w". Use one of: 2-iron'],
    ['a text without English', list({ steps: [{ ...step, do: { es: 'Bola' } }] }), 'do needs an English text'],
    ['a plain text', list({ steps: [{ ...step, check: 'It shows' }] }), 'check needs an English text'],
    ['a note without English', list({ steps: [{ ...step, note: 'Later' }] }), 'note needs an English text'],
    ['an unknown language', list({ steps: [{ ...step, do: { ...text, de: 'Ball' } }] }), 'text for "de"'],
    [
      'a line too long',
      list({ steps: [{ ...step, do: { en: 'x'.repeat(MAX_LINE_CHARS + 1) } }] }),
      'fit on the screen',
    ],
  ])('explains %s', (_name, broken, message) => {
    expect(listProblems(broken).join('\n')).toContain(message);
  });

  it('falls back to English', () => {
    expect(localText({ en: 'Chip', fr: 'Approche' }, 'fr')).toBe('Approche');
    expect(localText({ en: 'Chip', es: ' ' }, 'es')).toBe('Chip');
    expect(localText({ en: 'Chip' }, 'pt')).toBe('Chip');
  });
});
