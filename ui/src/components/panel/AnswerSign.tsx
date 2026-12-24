/** Drawn, not typed: the kiosk's fonts have no check mark. */
export function AnswerSign({ sign }: { sign: 'check' | 'cross' }) {
  return (
    <svg className="answer-sign" viewBox="0 0 24 24" aria-hidden="true">
      <path d={sign === 'check' ? 'M4 13l5.5 5.5L20 6' : 'M5.5 5.5l13 13M18.5 5.5l-13 13'} />
    </svg>
  );
}
