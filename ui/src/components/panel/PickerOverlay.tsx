import { useState, type CSSProperties } from 'react';
import { clubGroupLabel } from '../../i18n';
import { useI18n } from '../../i18n/useI18n';
import { usePhone } from '../../utils/phone';
import { PanelAction } from './PanelAction';
import { pickerGridRows, resolvePickerSection, type PickerSection } from './pickerSections';

interface PickerOverlayProps {
  title: string;
  selectedId: string;
  sections: ReadonlyArray<PickerSection>;
  onSelect: (id: string) => void;
  onClose: () => void;
  /** Word-length labels (training implements) use a slightly smaller type size. */
  wide?: boolean;
}

function Options({
  options,
  selectedId,
  onSelect,
}: {
  options: PickerSection['options'];
  selectedId: string;
  onSelect: (id: string) => void;
}) {
  return options.map((option) => (
    <button
      key={option.id}
      type="button"
      className={`picker-overlay__option${option.id === selectedId ? ' picker-overlay__option--selected' : ''}`}
      aria-pressed={option.id === selectedId}
      onClick={() => onSelect(option.id)}
    >
      {option.label}
    </button>
  ));
}

/** On a phone every group is on one page, so any club is one tap away. */
function PhoneSections({ sections, ...rest }: Pick<PickerOverlayProps, 'sections' | 'selectedId' | 'onSelect'>) {
  return (
    <div className="phone-picker">
      {sections.map(({ name, options }) => (
        <section key={name} aria-label={clubGroupLabel(name)}>
          {sections.length > 1 ? <h3>{clubGroupLabel(name)}</h3> : null}
          <div className="phone-picker__options">
            <Options options={options} {...rest} />
          </div>
        </section>
      ))}
    </div>
  );
}

/**
 * Full-screen picker from design doc 6a (`clubsOpen6`): a titled sheet of
 * hairline-bordered option buttons grouped by tab. Four columns span the
 * overlay; row height is capped so irons stay on screen.
 */
export function PickerOverlay({ title, selectedId, sections, onSelect, onClose, wide = false }: PickerOverlayProps) {
  const { t } = useI18n();
  const phone = usePhone();
  const [tappedSection, setTappedSection] = useState<string | null>(null);
  const sectionName = resolvePickerSection(sections, selectedId, tappedSection);
  const activeSection = sections.find((section) => section.name === sectionName) ?? sections[0];
  const options = activeSection?.options ?? [];
  const rows = pickerGridRows(sections);

  return (
    <div
      className={`picker-overlay${wide ? ' picker-overlay--wide' : ''}`}
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div className="picker-overlay__header">
        <span className="picker-overlay__title">{title}</span>
        <button
          type="button"
          className="picker-overlay__close"
          onClick={onClose}
          aria-label={t('picker.close', { title })}
        >
          ✕
        </button>
      </div>
      {phone ? <PhoneSections sections={sections} selectedId={selectedId} onSelect={onSelect} /> : null}
      {sections.length > 1 && !phone ? (
        <div className="picker-overlay__tabs" role="group" aria-label={t('picker.groups')}>
          {sections.map((section) => {
            const active = section.name === sectionName;
            return (
              <PanelAction
                key={section.name}
                variant={active ? 'primary' : 'secondary'}
                aria-pressed={active}
                onClick={() => setTappedSection(section.name)}
              >
                {clubGroupLabel(section.name)}
              </PanelAction>
            );
          })}
        </div>
      ) : null}
      {phone ? null : (
        <div className="picker-overlay__body">
          <div className="picker-overlay__grid" style={{ '--picker-rows': String(rows) } as CSSProperties}>
            <Options options={options} selectedId={selectedId} onSelect={onSelect} />
          </div>
        </div>
      )}
    </div>
  );
}
