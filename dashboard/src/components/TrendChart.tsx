import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { clockTime } from '../format';
import { Empty, Legend } from './Panel';

const VIEW_H = 200;
const MIN_W = 280;
// Left padding fits the widest y-tick label ("$113.3K"); right fits the
// end-of-line direct labels.
const PAD = { top: 12, right: 62, bottom: 22, left: 66 };

/**
 * Track the container's real pixel width.
 *
 * The viewBox is sized to match, so 11px axis text renders at 11px in a narrow
 * panel and a wide one alike. A fixed viewBox scaled by the browser would
 * shrink the labels to illegibility in the narrow column.
 */
function useMeasuredWidth(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(MIN_W);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;

    const observer = new ResizeObserver((entries) => {
      const measured = entries[0]?.contentRect.width ?? MIN_W;
      setWidth(Math.max(MIN_W, Math.round(measured)));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return [ref, width];
}

export interface Series {
  key: string;
  label: string;
  color: string;
  values: number[];
}

interface TrendChartProps {
  series: Series[];
  timestamps: string[];
  formatValue: (value: number) => string;
  /** Force the y-axis to span 0..1 (for rates). Otherwise scaled to the data. */
  unitScale?: boolean;
  emptyMessage: string;
}

/**
 * Multi-series line chart with a crosshair.
 *
 * One y-axis, always. Two measures on different scales get two of these rather
 * than a second axis — a dual axis aligns two arbitrary scales and invents a
 * correlation the data does not contain.
 */
export function TrendChart({
  series,
  timestamps,
  formatValue,
  unitScale = false,
  emptyMessage,
}: TrendChartProps): ReactNode {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [containerRef, VIEW_W] = useMeasuredWidth();
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);

  const length = timestamps.length;
  if (length < 2) {
    // Still rendered inside the measured container so the observer stays
    // attached across the empty -> populated transition.
    return (
      <div ref={containerRef}>
        <Empty message={emptyMessage} />
      </div>
    );
  }

  const allValues = series.flatMap((s) => s.values);
  const rawMax = allValues.length > 0 ? Math.max(...allValues) : 0;
  const max = unitScale ? 1 : rawMax > 0 ? rawMax * 1.15 : 1;

  const plotW = VIEW_W - PAD.left - PAD.right;
  const plotH = VIEW_H - PAD.top - PAD.bottom;

  const x = (index: number): number => PAD.left + (index / (length - 1)) * plotW;
  const y = (value: number): number => PAD.top + plotH - (value / max) * plotH;

  const ticks = [0, 0.25, 0.5, 0.75, 1].map((fraction) => fraction * max);

  const handleMove = (event: React.MouseEvent<SVGSVGElement>): void => {
    const svg = svgRef.current;
    if (!svg) return;
    const rect = svg.getBoundingClientRect();
    // Map client x into viewBox space, then onto the nearest sample.
    const viewX = ((event.clientX - rect.left) / rect.width) * VIEW_W;
    const fraction = (viewX - PAD.left) / plotW;
    const index = Math.round(fraction * (length - 1));
    setHoverIndex(Math.max(0, Math.min(length - 1, index)));
  };

  const hoverLabel = hoverIndex !== null ? timestamps[hoverIndex] : undefined;

  return (
    <div ref={containerRef} style={{ position: 'relative' }}>
      {series.length > 1 ? (
        <Legend items={series.map((s) => ({ label: s.label, color: s.color }))} />
      ) : null}

      <svg
        ref={svgRef}
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        width={VIEW_W}
        height={VIEW_H}
        role="img"
        aria-label={`${series.map((s) => s.label).join(' and ')} over time`}
        onMouseMove={handleMove}
        onMouseLeave={() => setHoverIndex(null)}
      >
        {/* Recessive grid */}
        {ticks.map((tick) => (
          <g key={tick}>
            <line
              x1={PAD.left}
              x2={VIEW_W - PAD.right}
              y1={y(tick)}
              y2={y(tick)}
              stroke="var(--gridline)"
              strokeWidth={1}
            />
            <text
              x={PAD.left - 8}
              y={y(tick) + 4}
              textAnchor="end"
              fontSize={11}
              fill="var(--text-muted)"
              style={{ fontVariantNumeric: 'tabular-nums' }}
            >
              {formatValue(tick)}
            </text>
          </g>
        ))}

        {/* Baseline */}
        <line
          x1={PAD.left}
          x2={VIEW_W - PAD.right}
          y1={PAD.top + plotH}
          y2={PAD.top + plotH}
          stroke="var(--axis)"
          strokeWidth={1}
        />

        {/* Time axis: first and last only, so labels never collide */}
        <text x={PAD.left} y={VIEW_H - 4} fontSize={11} fill="var(--text-muted)">
          {clockTime(timestamps[0] ?? '')}
        </text>
        <text
          x={VIEW_W - PAD.right}
          y={VIEW_H - 4}
          textAnchor="end"
          fontSize={11}
          fill="var(--text-muted)"
        >
          {clockTime(timestamps[length - 1] ?? '')}
        </text>

        {/* Crosshair */}
        {hoverIndex !== null ? (
          <line
            x1={x(hoverIndex)}
            x2={x(hoverIndex)}
            y1={PAD.top}
            y2={PAD.top + plotH}
            stroke="var(--axis)"
            strokeWidth={1}
          />
        ) : null}

        {series.map((s) => {
          const path = s.values
            .map((value, index) => `${index === 0 ? 'M' : 'L'}${x(index)},${y(value)}`)
            .join(' ');
          const lastValue = s.values[length - 1];

          return (
            <g key={s.key}>
              <path d={path} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" />
              {/* Direct label at the line end — identity without the legend */}
              {lastValue !== undefined ? (
                <text
                  x={VIEW_W - PAD.right + 6}
                  y={y(lastValue) + 4}
                  fontSize={11}
                  fill="var(--text-secondary)"
                  style={{ fontVariantNumeric: 'tabular-nums' }}
                >
                  {formatValue(lastValue)}
                </text>
              ) : null}
              {/* Hover marker, ringed in the surface so it reads over the line */}
              {hoverIndex !== null && s.values[hoverIndex] !== undefined ? (
                <circle
                  cx={x(hoverIndex)}
                  cy={y(s.values[hoverIndex])}
                  r={4}
                  fill={s.color}
                  stroke="var(--surface-1)"
                  strokeWidth={2}
                />
              ) : null}
            </g>
          );
        })}
      </svg>

      {hoverIndex !== null && hoverLabel ? (
        <div
          style={{
            position: 'absolute',
            top: 0,
            right: 0,
            background: 'var(--surface-1)',
            border: '1px solid var(--border)',
            borderRadius: 8,
            padding: '6px 9px',
            fontSize: 12,
            pointerEvents: 'none',
          }}
        >
          <div style={{ fontWeight: 600, marginBottom: 2 }}>{clockTime(hoverLabel)}</div>
          {series.map((s) => {
            const value = s.values[hoverIndex];
            return (
              <div key={s.key} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <span className="swatch" style={{ background: s.color }} aria-hidden="true" />
                <span style={{ color: 'var(--text-secondary)' }}>{s.label}</span>
                <span style={{ marginLeft: 'auto', fontVariantNumeric: 'tabular-nums' }}>
                  {value === undefined ? '—' : formatValue(value)}
                </span>
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
