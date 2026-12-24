/** Small pictures for the practice cards. Colours come from PracticePanel.css. */

export function WedgeArt() {
  return (
    <svg viewBox="0 0 270 96" aria-hidden="true">
      {[0, 1, 2].map((row) =>
        [0, 1, 2].map((column) => (
          <rect
            key={`${row}${column}`}
            className={row * 3 + column < 7 ? 'practice-art__on' : 'practice-art__off'}
            x={column * 92}
            y={row * 33}
            width="84"
            height="27"
            rx="7"
          />
        ))
      )}
    </svg>
  );
}

export function TargetArt() {
  return (
    <svg viewBox="0 0 270 96" aria-hidden="true">
      <ellipse className="practice-art__off" cx="135" cy="74" rx="118" ry="20" />
      <ellipse className="practice-art__on" cx="135" cy="74" rx="64" ry="11" />
      <path className="practice-art__pole" d="M135 74V12" />
      <path className="practice-art__flag" d="M135 12l34 11-34 11z" />
      <circle className="practice-art__ball" cx="102" cy="77" r="5" />
      <circle className="practice-art__ball" cx="188" cy="70" r="5" />
    </svg>
  );
}

export function ProvingArt() {
  return (
    <svg viewBox="0 0 270 96" aria-hidden="true">
      {[0, 1, 2].map((row) =>
        [0, 1, 2, 3, 4].map((column) => (
          <circle
            key={`${row}${column}`}
            className={row * 5 + column < 8 ? 'practice-art__on' : 'practice-art__off'}
            cx={27 + column * 54}
            cy={14 + row * 34}
            r="12"
          />
        ))
      )}
    </svg>
  );
}
