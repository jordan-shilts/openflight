import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { Shot } from '../../types/shot';
import { ClubSpeeds } from './ClubSpeeds';

const swing = (club_speed_mph: number | null) =>
  ({
    club: '7-iron',
    ball_speed_mph: 110,
    club_speed_mph,
    smash_factor: null,
    timestamp: '2026-12-24T10:00:00Z',
  }) as unknown as Shot;

const page = (shot: Shot) => renderToString(<ClubSpeeds shot={shot} earlier={[swing(80), swing(82)]} />);

describe('ClubSpeeds', () => {
  it('lights the bar of the shot on the page', () => {
    expect(page(swing(84)).match(/bar--latest/g)).toHaveLength(1);
  });

  it('lights no earlier bar when this shot had no club speed', () => {
    expect(page(swing(null))).not.toContain('bar--latest');
  });
});
