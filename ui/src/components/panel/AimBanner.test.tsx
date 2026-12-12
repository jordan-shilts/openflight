import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AimBannerView } from './AimBanner';
import { currentAimStatus } from './squareLevel';

const render = (status: string | null) => renderToString(<AimBannerView status={status} />);

describe('AimBannerView', () => {
  it('says sideways is not measured while the monitor is turned', () => {
    const html = render('moved');
    expect(html).toContain('role="alert"');
    expect(html).toContain('Sideways not measured');
    expect(html).toContain('Monitor turned. Setup → Set straight line');
  });

  it('says sideways is not aimed before the line is set', () => {
    const html = render('unset');
    expect(html).toContain('Sideways not aimed');
    expect(html).toContain('Setup → Set straight line');
  });

  it('shows nothing while the camera is aimed', () => {
    for (const status of ['set', 'followed', 'unverified', 'scene_lost', null]) {
      expect(render(status)).toBe('');
    }
  });
});

describe('currentAimStatus', () => {
  it("takes Setup's live state over the last shot", () => {
    expect(currentAimStatus('set', 'moved')).toBe('set');
    expect(currentAimStatus('moved', 'set')).toBe('moved');
  });

  it("falls back to the last shot's, then to none", () => {
    expect(currentAimStatus(null, 'moved')).toBe('moved');
    expect(currentAimStatus(undefined, undefined)).toBeNull();
  });
});
