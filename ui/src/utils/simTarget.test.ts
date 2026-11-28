import { describe, expect, it } from 'vitest';
import { simDisplayNames, simProtocolLabel, simsReceiving, simTargetLabel } from './simTarget';

describe('simulator target names', () => {
  it('names the protocol, with a number for further sims on it', () => {
    expect(simTargetLabel('gspro')).toBe('GSPro');
    expect(simTargetLabel('gspro-2')).toBe('GSPro 2');
    expect(simTargetLabel('partee-3')).toBe('PAR-TEE 3');
    expect(simTargetLabel('something-else')).toBe('something-else');
  });

  it('names the protocol alone for the tooltip', () => {
    expect(simProtocolLabel('gspro-2')).toBe('GSPro');
    expect(simProtocolLabel('opengolfsim')).toBe('OpenGolfSim');
  });

  it('prefers the name the simulator gave itself', () => {
    expect(simDisplayNames([{ target: 'gspro', peer: 'Open-Birdie', port: 921 }])).toEqual(['Open-Birdie']);
  });

  it('tells two games of the same name apart by port', () => {
    const names = simDisplayNames([
      { target: 'gspro', peer: 'Open-Birdie', port: 930 },
      { target: 'gspro-2', peer: '', port: 921 },
      { target: 'gspro-3', peer: 'Open-Birdie', port: 9921 },
    ]);

    expect(names).toEqual(['Open-Birdie :930', 'GSPro 2', 'Open-Birdie :9921']);
  });
});

describe('which game is getting the shots', () => {
  it('names a simulator by where it runs', () => {
    expect(simDisplayNames([{ target: 'gspro', peer: 'Open-Birdie', place: 'Mac', port: 921 }])).toEqual(['Mac']);
  });

  it('lists the connected places and leaves out the ones that are off', () => {
    const sims = [
      { target: 'gspro', state: 'connected', peer: 'Open-Birdie', place: 'Mac', port: 921 },
      { target: 'gspro-2', state: 'connecting', place: 'Mac (for PC)', port: 930 },
      { target: 'gspro-3', state: 'connected', peer: 'Open-Birdie', place: 'Pi', port: 9921 },
    ];

    expect(simsReceiving(sims)).toBe('Mac + Pi');
    expect(simsReceiving(sims.slice(1, 2))).toBe('');
  });

  it('names a stand-in only while no other game is connected', () => {
    const mac = { target: 'gspro', state: 'connected', place: 'Mac', port: 921 };
    const pi = { target: 'gspro-3', state: 'connected', place: 'Pi', port: 9921, fallback: true };

    expect(simsReceiving([mac, pi])).toBe('Mac');
    expect(simsReceiving([{ ...mac, state: 'connecting' }, pi])).toBe('Pi');
    expect(simsReceiving([pi])).toBe('Pi');
  });
});
