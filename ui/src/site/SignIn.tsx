import { useState } from 'react';
import { useI18n } from '../i18n/useI18n';
import { useSiteStore, type KeyProblem } from './useSiteStore';

const PROBLEMS = {
  wrong: 'site.wrongKey',
  oldCode: 'site.oldCode',
  unreachable: 'site.unreachable',
} as const satisfies Record<KeyProblem, string>;

/** Where a signed-out device lands: the way in is the monitor's code. The key is for when the monitor is not there. */
export function SignIn() {
  const { t } = useI18n();
  const keyProblem = useSiteStore((state) => state.keyProblem);
  const signIn = useSiteStore((state) => state.signIn);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    await signIn(text);
    setBusy(false);
  };

  return (
    <main className="panel-app__main site-page">
      <form
        className="site-page__box"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h1 className="page__title">{t('site.scan')}</h1>
        <p className="page__note">{t('site.scanHow')}</p>
        {keyProblem ? (
          <p className="page__note page__note--warn" role="alert">
            {t(PROBLEMS[keyProblem])}
          </p>
        ) : null}
        <details className="site-page__other">
          <summary>{t('site.useKey')}</summary>
          <input
            className="site-page__key"
            type="password"
            name="key"
            autoComplete="current-password"
            autoCapitalize="none"
            spellCheck={false}
            aria-label={t('site.key')}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <button type="submit" className="page__button" disabled={busy || text.trim() === ''}>
            {t('site.signIn')}
          </button>
        </details>
      </form>
    </main>
  );
}
