import { useRef } from 'react';
import { useChartSize } from '../../hooks/useFlightPlayback';
import { CHART_HEIGHT, CHART_WIDTH, DispersionChart, type DispersionChartProps } from './DispersionChart';

const DEFAULT_SIZE = { width: CHART_WIDTH, height: CHART_HEIGHT, rem: 16 };

/** The landing pattern, filling whatever room its page gives it. */
export function LandingPicture(props: Omit<DispersionChartProps, 'height'>) {
  const holderRef = useRef<HTMLDivElement>(null);
  const { width, height } = useChartSize(holderRef, DEFAULT_SIZE);
  return (
    <div ref={holderRef} className="landing-picture">
      <DispersionChart {...props} height={(CHART_WIDTH * height) / width} />
    </div>
  );
}
