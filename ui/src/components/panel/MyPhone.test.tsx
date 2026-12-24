import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AccessAlert } from './AccessAlert';
import { MyPhoneCode, MyPhoneCount } from './MyPhone';

const noop = () => {};
const URL = 'http://192.168.1.23:8080';
const paired = (count: number) => ({ code: 'ABCD2345', expires_in_s: 300, count });

describe('MyPhoneCode', () => {
  it('shows the code as a picture and as an address to type', () => {
    const html = renderToString(<MyPhoneCode url={URL} pairing={paired(0)} onRetry={noop} />);
    expect(html).toContain('aria-label="QR code that makes a phone yours"');
    expect(html).toContain('http://192.168.1.23:8080/#my-phone=ABCD2345');
  });

  it('offers another try when there is no code', () => {
    const html = renderToString(<MyPhoneCode url={URL} pairing={null} onRetry={noop} />);
    expect(html).toContain('gave no code');
    expect(html).toContain('Try again');
  });
});

describe('MyPhoneCount', () => {
  const render = (count: number, forgetFailed = false) =>
    renderToString(<MyPhoneCount pairing={paired(count)} forgetFailed={forgetFailed} onForget={noop} />);

  it('forgets phones only when there are some, or when that failed', () => {
    expect(render(0)).toBe('');
    expect(render(2)).toContain('Your phones: 2');
    expect(render(2)).toContain('Forget all phones');
    expect(render(0, true)).toContain('Forget all phones');
    expect(render(0, true)).toContain('role="alert"');
  });
});

describe('AccessAlert', () => {
  it('stays away until there is something to say', () => {
    expect(renderToString(<AccessAlert />)).toBe('');
  });

  it('says who can do what was refused', () => {
    expect(renderToString(<AccessAlert notice="refused" />)).toContain('Only the owner can do that');
  });

  it('shows good news as good news', () => {
    expect(renderToString(<AccessAlert notice="paired" />)).toContain('app-alert--done');
  });
});
