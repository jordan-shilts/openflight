import { describe, expect, it } from 'vitest';
import { renderToString } from 'react-dom/server';
import { BallSection, MenuSheet } from './MenuSheet';
import { setActiveLocale } from '../../i18n';
import { useSystemStore } from '../../stores/useSystemStore';
import type { PowerStatus } from '../../types/power';
import type { BallProfileState } from '../../types/socket';

function renderMenu() {
  return renderToString(<MenuSheet onClose={() => {}} onShutdown={() => {}} />);
}

describe('MenuSheet profiles', () => {
  it('does not manage profiles in the menu', () => {
    const html = renderMenu();

    expect(html).not.toContain('menu-sheet__section-title">Profile');
    expect(html).not.toContain('Add profile');
    expect(html).not.toContain('menu-sheet__input');
  });
});

describe('MenuSheet language', () => {
  it('offers a language dropdown with the shipped locales', () => {
    const html = renderMenu();

    expect(html).toContain('menu-sheet__section-title">Language');
    expect(html).toContain('aria-label="Language"');
    expect(html).toContain('>English</option>');
    expect(html).toContain('>Español</option>');
    expect(html).toContain('>Français</option>');
    expect(html).toContain('>Português</option>');
  });
});

describe('MenuSheet ball', () => {
  const ballProfile: BallProfileState = {
    key: 'plastic',
    name: 'Hard plastic ball',
    mass_g: 12,
    diameter_mm: 42,
    profiles: [
      { key: 'golf', name: 'Golf ball' },
      { key: 'foam', name: 'Foam ball' },
      { key: 'wiffle', name: 'Plastic ball with holes' },
      { key: 'plastic', name: 'Hard plastic ball' },
      { key: 'tennis', name: 'Tennis ball' },
    ],
  };

  it('hides the ball picker until the server reports the ball in play', () => {
    expect(renderMenu()).not.toContain('aria-label="Ball"');
    expect(renderToString(<BallSection ballProfile={null} />)).toBe('');
    expect(renderToString(<BallSection ballProfile={{ ...ballProfile, profiles: [] }} />)).toBe('');
  });

  it('offers every ball the server can fly, with the one in play selected', () => {
    const html = renderToString(<BallSection ballProfile={ballProfile} onSelectBall={() => {}} />);

    expect(html).toContain('menu-sheet__section-title">Ball');
    expect(html).toContain('aria-label="Ball"');
    expect(html).toContain('<option value="golf">Golf ball</option>');
    expect(html).toContain('<option value="wiffle">Plastic ball with holes</option>');
    expect(html).toContain('<option value="plastic" selected="">Hard plastic ball</option>');
    expect(html).toContain('<option value="tennis">Tennis ball</option>');
  });

  it('names the balls in the active locale', () => {
    setActiveLocale('fr');
    try {
      const html = renderToString(<BallSection ballProfile={ballProfile} />);
      expect(html).toContain('menu-sheet__section-title">Balle');
      expect(html).toContain('>Balle en plastique trouée</option>');
      expect(html).toContain('>Tennis ball</option>');
    } finally {
      setActiveLocale('en');
    }
  });
});

describe('MenuSheet battery', () => {
  it('does not show battery in the menu, even when telemetry is present', () => {
    const powerStatus: PowerStatus = {
      available: true,
      provider: 'geekworm',
      state: 'on_battery',
      battery_percent: 64.2,
      battery_voltage_v: 3.81,
      external_power: false,
      updated_at: '2026-08-20T12:00:00+00:00',
      error: null,
    };
    useSystemStore.setState({ powerStatus });

    const html = renderMenu();

    expect(html).not.toContain('menu-sheet__status-label">Battery');
    expect(html).not.toContain('power-status');
    expect(html).not.toContain('64%');

    useSystemStore.setState({ powerStatus: null });
  });
});
