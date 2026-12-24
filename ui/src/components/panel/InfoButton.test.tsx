import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { InfoButton } from './InfoButton';

describe('InfoButton', () => {
  it('names what it explains and keeps the words out of sight', () => {
    const html = renderToString(<InfoButton title="Carry">How far it flew</InfoButton>);
    expect(html).toContain('aria-label="About Carry"');
    expect(html).not.toContain('How far it flew');
  });
});
