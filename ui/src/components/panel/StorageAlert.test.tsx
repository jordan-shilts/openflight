import { renderToString } from 'react-dom/server';
import { beforeEach, describe, expect, it } from 'vitest';
import { useSystemStore } from '../../stores/useSystemStore';
import { showsStorageAlert } from '../../utils/storageAlert';
import { StorageAlertView } from './StorageAlert';

const low = { low: true, free_gb: 18, swings_left: 1104 };
const plenty = { low: false, free_gb: 60, swings_left: 3680 };

describe('StorageAlertView', () => {
  it('says how many swings still fit and what to do, with a way to dismiss it', () => {
    const html = renderToString(<StorageAlertView status={low} dismissedAtGb={null} />);
    expect(html).toContain('Room for about 1104 swings.');
    expect(html).toContain('Turn on the computer that collects the recordings.');
    expect(html).toContain('Dismiss</button>');
  });

  it('stays away with plenty of space, before the first answer and once dismissed', () => {
    expect(renderToString(<StorageAlertView status={plenty} dismissedAtGb={null} />)).toBe('');
    expect(renderToString(<StorageAlertView status={null} dismissedAtGb={null} />)).toBe('');
    expect(renderToString(<StorageAlertView status={low} dismissedAtGb={18} />)).toBe('');
  });
});

describe('dismissing the low-space line', () => {
  const shows = () => {
    const { storageStatus, storageDismissedAtGb } = useSystemStore.getState();
    return showsStorageAlert(storageStatus, storageDismissedAtGb);
  };
  const { setStorageStatus, dismissStorageAlert } = useSystemStore.getState();

  beforeEach(() => {
    useSystemStore.setState({ storageStatus: null, storageDismissedAtGb: null });
    setStorageStatus(low);
  });

  it('holds until half of the space is gone', () => {
    expect(shows()).toBe(true);
    dismissStorageAlert();
    expect(shows()).toBe(false);
    setStorageStatus({ ...low, free_gb: 9.1 });
    expect(shows()).toBe(false);
    setStorageStatus({ ...low, free_gb: 9 });
    expect(shows()).toBe(true);
  });

  it('holds when a reconnect sends the same status again', () => {
    dismissStorageAlert();
    setStorageStatus({ ...low });
    expect(shows()).toBe(false);
  });

  it('warns afresh when the card fills again after space was freed', () => {
    setStorageStatus({ ...low, free_gb: 2 });
    dismissStorageAlert();
    setStorageStatus(plenty);
    expect(shows()).toBe(false);
    setStorageStatus(low);
    expect(shows()).toBe(true);
  });

  it('works on a full card too', () => {
    setStorageStatus({ low: true, free_gb: 0, swings_left: 0 });
    expect(shows()).toBe(true);
    dismissStorageAlert();
    expect(shows()).toBe(false);
  });
});
