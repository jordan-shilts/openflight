import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { ShutdownDialog } from './ShutdownDialog';

const noop = () => {};

describe('ShutdownDialog on the Pi (turns the monitor off)', () => {
  it('asks to turn off the monitor and says when it is safe to unplug', () => {
    const html = renderToString(<ShutdownDialog state="confirm" mode="system" onConfirm={noop} onCancel={noop} />);

    expect(html).toContain('Turn off the monitor?');
    // A Pi 5's LED turns from green to red once the OS has halted.
    expect(html).toContain('turns red');
    expect(html).not.toContain('green light to stop');
    expect(html).toContain('>Turn Off</button>');
    expect(html).toContain('>Cancel</button>');
    expect(html).toContain('aria-describedby="shutdown-dialog-detail"');
    expect(html).not.toContain('Close App');
  });

  it('keeps saying not to unplug while it powers off', () => {
    const html = renderToString(<ShutdownDialog state="pending" mode="system" onConfirm={noop} onCancel={noop} />);

    expect(html).toContain('Turning off the monitor…');
    expect(html).toContain('Don’t unplug yet');
    expect(html).toContain('aria-label="Turning off the monitor"');
    expect(html).not.toContain('>Turn Off</button>');
    expect(html).not.toContain('>Cancel</button>');
  });

  it('will not turn off while a swing is being measured', () => {
    const html = renderToString(
      <ShutdownDialog state="confirm" mode="system" swingInProgress onConfirm={noop} onCancel={noop} />
    );

    expect(html).toContain('A swing is still being measured');
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>Turn Off<\/button>/);
    expect(html).toContain('>Cancel</button>');
  });

  it('explains a refusal for a swing in progress', () => {
    const html = renderToString(
      <ShutdownDialog state="error" mode="system" errorCode="swing_in_progress" onConfirm={noop} onCancel={noop} />
    );

    expect(html).toContain('Could not start shutdown');
    expect(html).toContain('A swing is still being measured');
    expect(html).toContain('>Try Again</button>');
  });

  it('offers to close the app only when power-off is not set up', () => {
    const html = renderToString(
      <ShutdownDialog
        state="error"
        mode="system"
        errorCode="power_off_not_allowed"
        onConfirm={noop}
        onCancel={noop}
        onCloseApp={noop}
      />
    );

    expect(html).toContain('not set up to turn itself off');
    expect(html).toContain('>Close App</button>');
    expect(html).toContain('>Try Again</button>');
  });
});

describe('ShutdownDialog on a development machine (closes the app only)', () => {
  it('says the computer stays on', () => {
    const html = renderToString(<ShutdownDialog state="confirm" mode="app" onConfirm={noop} onCancel={noop} />);

    expect(html).toContain('Close OpenFlight?');
    expect(html).toContain('This computer stays on.');
    expect(html).toContain('>Close App</button>');
    expect(html).not.toContain('Turn Off');
  });

  it('defaults to the app-only wording for an older server', () => {
    const html = renderToString(<ShutdownDialog state="confirm" onConfirm={noop} onCancel={noop} />);

    expect(html).toContain('Close OpenFlight?');
  });

  it('replaces the confirmation controls with persistent shutdown feedback', () => {
    const html = renderToString(<ShutdownDialog state="pending" onConfirm={noop} onCancel={noop} />);

    expect(html).toContain('Shutting down OpenFlight…');
    expect(html).toContain('Safely stopping radar services');
    expect(html).toContain('role="dialog"');
    expect(html).toContain('aria-modal="true"');
    expect(html).toContain('aria-label="Shutting down OpenFlight"');
    expect(html).not.toContain('>Close App</button>');
    expect(html).not.toContain('>Cancel</button>');
  });

  it('keeps retry and cancel controls available after a request failure', () => {
    const html = renderToString(<ShutdownDialog state="error" onConfirm={noop} onCancel={noop} />);

    expect(html).toContain('Could not start shutdown');
    expect(html).toContain('Check the server and try again.');
    expect(html).toContain('aria-labelledby="shutdown-dialog-title"');
    expect(html).toContain('>Try Again</button>');
    expect(html).toContain('>Cancel</button>');
    expect(html).not.toContain('>Close App</button>');
  });
});
