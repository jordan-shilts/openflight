import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { DrillStatus } from '../../stores/useDrillStore';
import { DrillBanner } from './DrillBanner';

const press = () => {};
const render = (status: Partial<DrillStatus>) =>
  renderToString(
    <DrillBanner
      drill={{
        kind: 'targets',
        profileId: 'morgan',
        describe: () => ({ caption: 'Ball 1 of 10', headline: 'yds target', action: 'Stop', ...status }),
        onShot: press,
        onAction: press,
      }}
    />
  );

describe('DrillBanner', () => {
  it('sets the number to play on its own, with the words beside it', () => {
    const html = render({ number: '105', large: true });
    expect(html).toContain('drill-banner--large');
    expect(html).toContain('<span class="drill-banner__number">105</span> <span>yds target</span>');
    expect(html).not.toContain('aria-disabled');
  });

  it('puts the safe answer last, where Stop was', () => {
    const html = render({ action: 'Keep playing', confirm: { label: 'Yes, stop', onPress: press } });
    expect(html.indexOf('Yes, stop')).toBeLessThan(html.indexOf('Keep playing'));
  });

  it('looks inactive while the buttons settle', () => {
    const html = render({ settling: true, choices: [{ label: 'Right', sign: 'check', onPress: press }] });
    expect(html).toContain('drill-banner--settling');
    expect(html.match(/aria-disabled="true"/g)).toHaveLength(2);
    expect(html.match(/answer-sign/g)).toHaveLength(1);
  });
});
