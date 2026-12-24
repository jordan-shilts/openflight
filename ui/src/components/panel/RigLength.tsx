import { Fragment } from 'react';

/** A length with its digits large and its units small: "5 ft 2 in", "1.40 m", or a dash. */
export function RigLength({ text }: { text: string }) {
  return (
    <span className="rig-length">
      {text.split(' ').map((word, index) => (
        <Fragment key={index}>
          {index > 0 ? ' ' : null}
          {/^\p{L}/u.test(word) && index > 0 ? <small>{word}</small> : word}
        </Fragment>
      ))}
    </span>
  );
}
