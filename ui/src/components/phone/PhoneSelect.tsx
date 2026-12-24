interface PhoneSelectProps<T extends string> {
  ariaLabel: string;
  value: T;
  options: Array<{ id: T; name: string }>;
  onChange: (id: T) => void;
  /** Set to something other than its usual value. */
  active?: boolean;
}

/** A choice from a list, in a pill. The phone brings its own list, sized for a thumb. */
export function PhoneSelect<T extends string>({ ariaLabel, value, options, onChange, active }: PhoneSelectProps<T>) {
  return (
    <label className="phone-pill" data-active={active || undefined}>
      <span aria-hidden="true">{options.find(({ id }) => id === value)?.name}</span>
      <Chevron />
      <select aria-label={ariaLabel} value={value} onChange={(event) => onChange(event.target.value as T)}>
        {options.map(({ id, name }) => (
          <option key={id} value={id}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}

export function Chevron() {
  return (
    <svg className="phone-chevron" viewBox="0 0 12 8" aria-hidden="true">
      <path d="M1.5 1.5 6 6l4.5-4.5" />
    </svg>
  );
}
