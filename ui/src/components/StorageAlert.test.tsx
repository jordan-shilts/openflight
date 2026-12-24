import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { showsStorageAlert } from '../utils/storageAlert';
import { StorageAlert } from './StorageAlert';

const low = { low: true, free_gb: 18, swings_left: 1104 };

describe('StorageAlert', () => {
  it('says how many swings still fit', () => {
    const html = renderToString(<StorageAlert status={low} />);
    expect(html).toContain('Recording space is running low');
    expect(html).toContain('1104');
  });

  it('stays away with plenty of space or before the first answer', () => {
    expect(renderToString(<StorageAlert status={{ ...low, low: false }} />)).toBe('');
    expect(renderToString(<StorageAlert status={null} />)).toBe('');
  });

  it('comes back after a dismissal once half the space is gone', () => {
    expect(showsStorageAlert(low, 18)).toBe(false);
    expect(showsStorageAlert({ ...low, free_gb: 9 }, 18)).toBe(true);
  });
});
