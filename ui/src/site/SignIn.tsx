import { useState } from 'react';
import { useI18n } from '../i18n/useI18n';
import { useSiteStore } from './useSiteStore';

/**
 * Where a signed-out device lands. The key is pasted here rather than opened as
 * a link in the installed app: an iPhone keeps a home-screen app's cookies apart
 * from Safari's, so signing in there does not sign in here.
 */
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
        <h1 className="page__title">{t('site.title')}</h1>
        <p className="page__note">{t('site.pasteKey')}</p>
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
        <button type="submit" className="page__button page__button--primary" disabled={busy || text.trim() === ''}>
          {t('site.signIn')}
        </button>
        {keyProblem ? (
          <p className="page__note page__note--warn" role="alert">
            {t(keyProblem === 'wrong' ? 'site.wrongKey' : 'site.unreachable')}
          </p>
        ) : null}
      </form>
    </main>
  );
}
