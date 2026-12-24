import type { CameraCaptureSettings } from '../../stores/useCameraStore';
import { useI18n } from '../../i18n/useI18n';
import { CameraFeed } from '../CameraFeed';
import { PhoneHeader } from '../phone/PhoneHeader';

interface CameraPanelProps {
  captureSettings: CameraCaptureSettings;
  captureSettingsError: string | null;
  onUpdateCaptureSettings: (settings: Partial<CameraCaptureSettings>) => void;
}

/** High-speed capture setup and preview panel. */
export function CameraPanel({ captureSettings, captureSettingsError, onUpdateCaptureSettings }: CameraPanelProps) {
  const { t } = useI18n();
  return (
    <div className="panel camera-panel camera-panel--capture">
      <PhoneHeader title={t('nav.camera')} />
      <div className="panel__body camera-panel__body camera-panel__body--capture">
        <CameraFeed
          captureSettings={captureSettings}
          captureSettingsError={captureSettingsError}
          onUpdateCaptureSettings={onUpdateCaptureSettings}
        />
      </div>
    </div>
  );
}
