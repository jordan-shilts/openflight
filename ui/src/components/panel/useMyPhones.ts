import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchPairingCode, fetchPhoneCount, forgetAllPhones, type PairingCode } from '../../services/myPhone';

/** How soon a phone that was just paired shows in the count. */
const COUNT_EVERY_MS = 3000;

export interface MyPhones {
  pairing: PairingCode | 'loading' | null;
  forgetFailed: boolean;
  onRetry: () => void;
  onForget: () => void;
}

/** The single-use code that makes a phone the owner's. Kept fresh while it is on screen. */
export function useMyPhones(): MyPhones {
  const [pairing, setPairing] = useState<MyPhones['pairing']>('loading');
  const [forgetFailed, setForgetFailed] = useState(false);

  // Only the latest code asked for is shown: it made the ones before it useless.
  const latest = useRef(0);
  const load = useCallback(() => {
    latest.current += 1;
    const mine = latest.current;
    void fetchPairingCode().then((answer) => {
      if (mine === latest.current) setPairing(answer);
    });
  }, []);
  useEffect(load, [load]);

  useEffect(() => {
    if (pairing === 'loading' || pairing === null) return;
    // A code is spent once a phone took it, and ends by itself after a while.
    const renew = setTimeout(load, pairing.expires_in_s * 1000);
    const watch = setInterval(() => {
      void fetchPhoneCount().then((count) => {
        if (count !== null && count !== pairing.count) load();
      });
    }, COUNT_EVERY_MS);
    return () => {
      clearTimeout(renew);
      clearInterval(watch);
    };
  }, [pairing, load]);

  const onForget = () =>
    void forgetAllPhones().then((forgotten) => {
      setForgetFailed(!forgotten);
      load();
    });
  return { pairing, forgetFailed, onRetry: load, onForget };
}
