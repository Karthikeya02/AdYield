import type { ReactNode } from 'react';
import type { Heatmap as HeatmapData } from '../types';
import { compact, percent, shortDate, showLabel } from '../format';
import { Empty } from './Panel';
import { useTooltip } from './Tooltip';

const CELL = 26;
const GAP = 2; // surface gap so adjacent cells stay distinct
const ROW_LABEL_W = 104;

/**
 * Sequential ramp: one hue, light to dark, more-is-fuller.
 *
 * Magnitude on a grid is the textbook heatmap case. A single hue keeps it
 * readable under any colour vision — a rainbow ramp here would imply category
 * boundaries that do not exist in a continuous fill rate.
 */
const RAMP = [
  'var(--seq-0)',
  'var(--seq-100)',
  'var(--seq-200)',
  'var(--seq-300)',
  'var(--seq-400)',
  'var(--seq-500)',
  'var(--seq-600)',
  'var(--seq-700)',
] as const;

function rampColor(fillRate: number): string {
  if (fillRate <= 0) return RAMP[0];
  const step = Math.min(RAMP.length - 1, 1 + Math.floor(fillRate * (RAMP.length - 1)));
  return RAMP[step] ?? RAMP[0];
}

export function Heatmap({ data }: { data: HeatmapData }): ReactNode {
  const { tooltip, show, hide } = useTooltip();

  if (data.shows.length === 0 || data.dates.length === 0) {
    return <Empty message="No schedule loaded yet." />;
  }

  const byKey = new Map(data.cells.map((cell) => [`${cell.show_id}|${cell.date}`, cell]));

  const width = ROW_LABEL_W + data.dates.length * (CELL + GAP);
  const height = 18 + data.shows.length * (CELL + GAP);

  return (
    <>
      <div className="panel-scroll">
        <svg width={width} height={height} role="img" aria-label="Fill rate by show and air date">
          {/* Date axis — every other label, so they never collide */}
          {data.dates.map((date, column) =>
            column % 2 === 0 ? (
              <text
                key={date}
                x={ROW_LABEL_W + column * (CELL + GAP) + CELL / 2}
                y={11}
                textAnchor="middle"
                fontSize={10}
                fill="var(--text-muted)"
              >
                {shortDate(date)}
              </text>
            ) : null,
          )}

          {data.shows.map((showId, row) => (
            <g key={showId}>
              <text
                x={0}
                y={18 + row * (CELL + GAP) + CELL / 2 + 4}
                fontSize={12}
                fill="var(--text-secondary)"
              >
                {showLabel(showId)}
              </text>

              {data.dates.map((date, column) => {
                const cell = byKey.get(`${showId}|${date}`);
                const fillRate = cell?.fill_rate ?? 0;

                return (
                  <rect
                    key={date}
                    x={ROW_LABEL_W + column * (CELL + GAP)}
                    y={18 + row * (CELL + GAP)}
                    width={CELL}
                    height={CELL}
                    rx={3}
                    fill={cell ? rampColor(fillRate) : 'transparent'}
                    stroke={cell ? 'none' : 'var(--gridline)'}
                    strokeDasharray={cell ? undefined : '2 2'}
                    onMouseMove={(event) => {
                      if (!cell) return;
                      show(event, {
                        title: `${showLabel(showId)} · ${date}`,
                        rows: [
                          ['Fill rate', percent(cell.fill_rate)],
                          ['Sold', compact(cell.sold_impressions)],
                          ['Capacity', compact(cell.total_impressions)],
                          ['Guaranteed sold', compact(cell.sold_guaranteed)],
                          ['Programmatic sold', compact(cell.sold_programmatic)],
                          ['Slots', String(cell.slots)],
                        ],
                      });
                    }}
                    onMouseLeave={hide}
                  />
                );
              })}
            </g>
          ))}
        </svg>
      </div>

      <div className="scale" style={{ marginTop: 10 }}>
        <span>0%</span>
        <span className="scale-steps" aria-hidden="true">
          {RAMP.map((color) => (
            <i key={color} style={{ background: color }} />
          ))}
        </span>
        <span>100% filled</span>
      </div>

      {tooltip}
    </>
  );
}
