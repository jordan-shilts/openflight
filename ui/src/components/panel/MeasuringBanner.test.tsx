import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { MeasuringBannerView, type MeasuringBannerViewProps } from './MeasuringBanner';

function render(overrides: Partial<MeasuringBannerViewProps> = {}): string {
  return renderToString(
    <MeasuringBannerView state="ready" expectedS={null} elapsedS={0} waitId={1} notice={null} {...overrides} />
  ).replace(/<!-- -->/g, '');
}

describe('MeasuringBannerView', () => {
  it('renders nothing when no recorder is reporting', () => {
    expect(render({ state: 'offline' })).toBe('');
  });

  it('asks for the radar RESET when the radar does not answer', () => {
    const html = render({ state: 'no_radar' });

    expect(html).toContain('measuring-banner--fault');
    expect(html).toContain('Radar not answering');
    expect(html).toContain('Press RESET on the red radar board');
    expect(html).toContain('role="alert"');
    expect(html).not.toContain('Ready');
  });

  it('warns in place of Ready when the speed radar does not answer', () => {
    const html = render({ speedRadarOff: true });

    expect(html).toContain('Speed radar not answering');
    expect(html).toContain('Unplug the monitor for 10 seconds');
    expect(html).toContain('role="alert"');
  });

  it('still tells a miss while the speed radar is silent', () => {
    const html = render({ speedRadarOff: true, notice: 'no_ball', game: 'Mac' });

    expect(html).toContain('Game: Mac');

    expect(html).toContain('Ready');
    expect(html).toContain('No ball seen');
    expect(html).toContain('Speed radar not answering');
    expect(html).toContain('measuring-banner--fault');
  });

  it('says so when the recorder stopped or the monitor is lost, but only after one reported', () => {
    const stopped = render({ state: 'offline', recorderSeen: true });
    expect(stopped).toContain('Not measuring');
    expect(stopped).toContain('The recorder stopped');
    expect(stopped).toContain('role="alert"');
    expect(render({ state: 'offline', recorderSeen: true, connected: false })).toContain('Lost the monitor');
    expect(render({ state: 'offline', recorderSeen: false, connected: false })).toBe('');
  });

  it('says the TI radar is restarting while swings still record', () => {
    const html = render({ tiRadar: 'restarting' });

    expect(html).toContain('TI radar restarting');
    expect(html).toContain('Swings still record');
    expect(html).not.toContain('Swing when you like');
  });

  it('asks for the TI RESET once only the button is left, in place of Ready', () => {
    const html = render({ tiRadar: 'needs_reset' });

    expect(html).toContain('Press RESET on the TI radar');
    expect(html).toContain('role="alert"');
    expect(html).not.toContain('Swing when you like');
  });

  it('shows both radars when both are down: the speed radar is not hidden by the TI', () => {
    const html = render({ tiRadar: 'needs_reset', speedRadarOff: true, game: 'Mac' });

    expect(html).toContain('Press RESET on the TI radar');
    expect(html).toContain('Speed radar not answering');
    expect(html).toContain('Unplug the monitor for 10 seconds');
    expect(html.match(/Game: Mac/g)).toHaveLength(1);
  });

  it('tells a missed swing while the TI radar is down, and that the speed radar re-arms', () => {
    const html = render({ tiRadar: 'needs_reset', notice: 'missed', speedRadarArming: true });

    expect(html).toContain('Press RESET on the TI radar');
    expect(html).toContain('Swing missed');
    expect(html).toContain('Speed radar not ready');
  });

  it('says why the last swing gave no shot, once', () => {
    const noticeReason = { code: 'no_ball_weak_reading', text: 'x' };
    const html = render({ notice: 'no_ball', noticeReason });
    expect(html).toContain('No ball seen');
    expect(html).toContain('Radar reading too weak');

    const same = render({ notice: 'no_ball', noticeReason: { code: 'no_ball_nothing', text: 'x' } });
    expect(same.match(/No ball seen/g)).toHaveLength(1);

    const newer = render({ notice: 'failed', noticeReason: { code: 'from_a_newer_recorder', text: 'Its own words' } });
    expect(newer).toContain('Its own words');
  });

  it('never hides a standing warning behind the reason for a miss', () => {
    const stopped = 'The radar side stopped; swings are not being measured';
    const html = render({
      notice: 'no_ball',
      noticeReason: { code: 'no_ball_weak_reading', text: 'x' },
      radarNotice: stopped,
    });

    expect(html).toContain('No ball seen');
    expect(html).toContain(stopped);
    expect(html).not.toContain('Radar reading too weak');
  });

  it("shows a missed swing and the recorder's Net notice together", () => {
    const html = render({ notice: 'missed', radarNotice: 'Setup Net cuts the TI ball line' });

    expect(html).toContain('Swing missed');
    expect(html).toContain('Setup Net cuts the TI ball line');
  });

  it('stops asking for RESET once the TI answers, and says not to press it again', () => {
    const html = render({ tiRadar: 'starting' });

    expect(html).toContain('Radar starting');
    expect(html).toContain('Don&#x27;t press RESET again');
    expect(html).not.toContain('Press RESET on the TI radar');
    expect(html).not.toContain('role="alert"');
  });

  it("shows the recorder's Net notice as the Ready line's detail", () => {
    const html = render({ radarNotice: 'Setup Net cuts the TI ball line' });

    expect(html).toContain('Ready');
    expect(html).toContain('Setup Net cuts the TI ball line');
    expect(html).not.toContain('Swing when you like');
  });

  it('asks for the TI RESET over the Net notice', () => {
    const html = render({ tiRadar: 'needs_reset', radarNotice: 'Setup Net cuts the TI ball line' });

    expect(html).toContain('Press RESET on the TI radar');
    expect(html).not.toContain('Setup Net cuts the TI ball line');
  });

  it('shows the measuring wait over the TI state', () => {
    expect(render({ state: 'measuring', tiRadar: 'needs_reset' })).not.toContain('Press RESET');
  });

  it('says which game is getting the shots', () => {
    const html = render({ game: 'Mac' });

    expect(html).toContain('measuring-banner__game');
    expect(html).toContain('Game: Mac');
    expect(html).not.toContain('measuring-banner__game--none');
  });

  it('says so when a game is set up but none is connected', () => {
    const html = render({ game: '' });

    expect(html).toContain('measuring-banner__game--none');
    expect(html).toContain('No game connected');
  });

  it('says nothing of games when none is set up', () => {
    expect(render({ game: null })).not.toContain('measuring-banner__game');
    expect(render()).not.toContain('measuring-banner__game');
  });

  it('keeps the game in view while measuring', () => {
    expect(render({ state: 'measuring', expectedS: 7.3, game: 'Mac + Pi' })).toContain('Game: Mac + Pi');
  });

  it('says Ready and nothing more', () => {
    const html = render();

    expect(html).toContain('measuring-banner--ready');
    expect(html).toContain('Ready');
    expect(html).not.toContain('measuring-banner__fill');
  });

  it('says to wait while the radar is read, with a bar timed to the read', () => {
    const html = render({ state: 'measuring', expectedS: 7.3 });

    expect(html).toContain('measuring-banner--measuring');
    expect(html).toContain('Measuring');
    expect(html).toContain('Wait for Ready');
    expect(html).toContain('--measuring-from:0.000');
    expect(html).toContain('--measuring-duration:7.30s');
  });

  it('starts the bar part-way for a screen that joined mid-wait', () => {
    const html = render({ state: 'measuring', expectedS: 8, elapsedS: 2 });

    expect(html).toContain('--measuring-from:0.250');
    expect(html).toContain('--measuring-duration:6.00s');
  });

  it('holds a full bar when the read runs long', () => {
    const html = render({ state: 'measuring', expectedS: 7, elapsedS: 9 });

    expect(html).toContain('--measuring-from:1.000');
    expect(html).toContain('--measuring-duration:0.00s');
  });

  it('falls back to the usual read time when none was given', () => {
    expect(render({ state: 'measuring', expectedS: null })).toContain('--measuring-duration:7.30s');
  });

  it.each([
    ['no_ball', 'No ball seen'],
    ['failed', 'Swing not read'],
    ['not_shown', 'Hit measured, but it did not reach the screen'],
  ] as const)('explains a wait that produced no shot (%s)', (notice, copy) => {
    const html = render({ notice });

    expect(html).toContain('Ready');
    expect(html).toContain(copy);
  });

  it('says a swing in the readout was missed', () => {
    const html = render({ notice: 'missed' });

    expect(html).toContain('Ready');
    expect(html).toContain('Swing missed');
  });

  it('is not a plain Ready while the speed radar re-arms', () => {
    const html = render({ speedRadarArming: true });

    expect(html).toContain('Speed radar not ready');
    expect(html).toContain('A swing now gets no club speed');
    expect(html).not.toContain('measuring-banner--ready');
  });

  it('announces changes to assistive tech', () => {
    expect(render()).toContain('role="status"');
    expect(render({ state: 'measuring' })).toContain('aria-live="polite"');
  });

  it('sizes its type in rem so it follows the kiosk', () => {
    const css = readFileSync(fileURLToPath(new URL('./MeasuringBanner.css', import.meta.url)), 'utf8');

    expect(css).not.toMatch(/font-size:\s*[\d.]+px/);
    expect(css).toMatch(/\.measuring-banner__notice\s*{[^}]*font-size:\s*2\.5rem/);
  });

  it('keeps every row readable: text at least 4.5 to 1 on its colour', () => {
    const css = readFileSync(fileURLToPath(new URL('./MeasuringBanner.css', import.meta.url)), 'utf8');
    const luminance = (hex: string) =>
      [1, 3, 5]
        .map((at) => parseInt(hex.slice(at, at + 2), 16) / 255)
        .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
        .reduce((sum, c, index) => sum + c * [0.2126, 0.7152, 0.0722][index], 0);
    const contrast = (a: string, b: string) => {
      const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y);
      return (high + 0.05) / (low + 0.05);
    };
    const [green, amber, red] = [...css.matchAll(/--row-ground: (#\w{6})/g)].map((match) => match[1]);
    const [white, dark] = [...css.matchAll(/--row-ink: (#\w{6})/g)].map((match) => match[1]);
    const fill = css.match(/__fill {[^}]*background: (#\w{6})/)?.[1] ?? '';

    for (const [ink, ground] of [
      [white, green],
      [white, red],
      [dark, amber],
      [dark, fill],
    ]) {
      expect(contrast(ink, ground), `${ink} on ${ground}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});
