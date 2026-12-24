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

    expect(html).toContain('measuring-banner--no-radar');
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
    expect(html).not.toContain('Swing when you like');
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

  it('stops asking for RESET once the TI answers, and says not to press it again', () => {
    const html = render({ tiRadar: 'starting' });

    expect(html).toContain('Radar starting');
    expect(html).toContain("Don&#x27;t press RESET again");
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

  it('says Ready, and that the next swing can go', () => {
    const html = render();

    expect(html).toContain('measuring-banner--ready');
    expect(html).toContain('Ready');
    expect(html).toContain('Swing when you like');
    expect(html).not.toContain('measuring-banner__fill');
  });

  it('says to wait while the radar is read, with a bar timed to the read', () => {
    const html = render({ state: 'measuring', expectedS: 7.3 });

    expect(html).toContain('measuring-banner--measuring');
    expect(html).toContain('Measuring');
    expect(html).toContain('Wait for Ready before the next swing');
    expect(html).toContain('--measuring-from:0.000');
    expect(html).toContain('--measuring-duration:7.30s');
    expect(html).not.toContain('Swing when you like');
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
    ['no_ball', 'No ball seen on that one'],
    ['failed', 'The radar read failed on that one'],
  ] as const)('explains a wait that produced no shot (%s)', (notice, copy) => {
    const html = render({ notice });

    expect(html).toContain('Ready');
    expect(html).toContain(copy);
    expect(html).not.toContain('Swing when you like');
  });

  it('announces changes to assistive tech', () => {
    expect(render()).toContain('role="status"');
    expect(render({ state: 'measuring' })).toContain('aria-live="polite"');
  });

  it('sizes its type in rem so it follows the kiosk', () => {
    const css = readFileSync(fileURLToPath(new URL('./MeasuringBanner.css', import.meta.url)), 'utf8');

    expect(css).not.toMatch(/font-size:\s*[\d.]+px/);
    expect(css).toMatch(/\.measuring-banner__label\s*{[^}]*font-size:\s*[\d.]+rem/);
  });
});
