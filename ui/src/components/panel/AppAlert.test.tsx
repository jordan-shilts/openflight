import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AppAlert } from './AppAlert';

describe('AppAlert', () => {
  it('says what went wrong, and which alert its button puts away', () => {
    const html = renderToString(
      <AppAlert title="Lost" detail="Why" dismissLabel="Dismiss lost" onDismiss={() => {}} />
    );

    expect(html).toContain('class="app-alert app-alert--fault" role="alert"');
    expect(html).toContain('<strong>Lost</strong><span>Why</span>');
    expect(html).toContain('aria-label="Dismiss lost">Dismiss<');
  });
});
