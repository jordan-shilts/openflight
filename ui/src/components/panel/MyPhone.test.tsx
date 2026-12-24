import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AccessAlert } from './AccessAlert';
import { MyPhoneView } from './MyPhone';

const noop = () => {};
const render = (count: number, forgetFailed = false) =>
  renderToString(
    <MyPhoneView
      url="http://192.168.1.23:8080"
      pairing={{ code: 'ABCD2345', expires_in_s: 300, count }}
      forgetFailed={forgetFailed}
      onRetry={noop}
      onForget={noop}
    />
  );

describe('MyPhoneView', () => {
  it('shows the code as a picture and as an address to type', () => {
    const html = render(0);
    expect(html).toContain('aria-label="QR code that makes a phone yours"');
    expect(html).toContain('http://192.168.1.23:8080/#my-phone=ABCD2345');
    expect(html).toContain('Your phones: 0');
    expect(html).not.toContain('Forget all phones');
  });

  it('forgets phones only when there are some, or when that failed', () => {
    expect(render(2)).toContain('Forget all phones');
    expect(render(0, true)).toContain('Forget all phones');
    expect(render(0, true)).toContain('role="alert"');
  });

  it('offers another try when there is no code', () => {
    const html = renderToString(
      <MyPhoneView url="http://192.168.1.23:8080" pairing={null} onRetry={noop} onForget={noop} />
    );
    expect(html).toContain('No code');
    expect(html).toContain('Try again');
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
