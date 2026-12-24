import { useEffect, useMemo, useRef } from 'react';
import { useRangeSize } from './useRangeSize';
import { useUnitPreference } from '../../state/useUnitPreference';
import { paintBackdrop } from './rangeBackdrop';
import { sceneView } from './rangeDrawing';
import './EmptyRange.css';

const DEFAULT_SIZE = { width: 1024, height: 528, rem: 24 };

/** The empty range, behind a screen's tiles; its distances show only where nothing lies over them. */
export function EmptyRange({ labels = false }: { labels?: boolean }) {
  const holderRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const { unitSystem } = useUnitPreference();
  const size = useRangeSize(holderRef, DEFAULT_SIZE);
  const view = useMemo(() => sceneView(size, 0), [size]);
  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (canvas && ctx) paintBackdrop(canvas, ctx, view, unitSystem, labels);
  }, [view, unitSystem, labels]);
  return (
    <div ref={holderRef} className="empty-range" aria-hidden="true">
      <canvas ref={canvasRef} style={{ height: view.height + view.foot }} />
    </div>
  );
}
