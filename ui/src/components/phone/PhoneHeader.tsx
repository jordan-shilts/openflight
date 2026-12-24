import { usePhone } from '../../utils/phone';
import { PanelHeader } from '../panel/PanelHeader';

/** The name of a page that has no room for one on the monitor. A phone needs it, with the way back. */
export function PhoneHeader({ title }: { title: string }) {
  return usePhone() ? <PanelHeader title={title} /> : null;
}
