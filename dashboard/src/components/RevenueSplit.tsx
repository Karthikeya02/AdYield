import type { ReactNode } from 'react';
import type { RevenueSnapshot } from '../types';
import { money, percent } from '../format';
import { Empty, Legend, Panel } from './Panel';
import { useTooltip } from './Tooltip';

const HEIGHT = 34;
const GAP = 2; // surface-coloured gap between adjacent fills

/**
 * Guaranteed vs programmatic revenue — the headline yield-management metric.
 *
 * Part-to-whole with two segments, so a horizontal stacked bar: a two-slice pie
 * would be harder to read and impossible to label cleanly. Both segments are
 * direct-labelled, so the split survives without the legend or colour.
 */
export function RevenueSplit({ revenue }: { revenue: RevenueSnapshot }): ReactNode {
  const { tooltip, show, hide } = useTooltip();
  const total = revenue.guaranteed + revenue.programmatic;

  const legend = [
    { label: 'Guaranteed', color: 'var(--guaranteed)' },
    { label: 'Programmatic', color: 'var(--programmatic)' },
  ];

  if (total <= 0) {
    return (
      <Panel title="Revenue split" note="Guaranteed versus programmatic, by booked value.">
        <Empty message="No revenue booked yet." />
      </Panel>
    );
  }

  const guaranteedShare = revenue.guaranteed / total;
  const segments = [
    {
      key: 'guaranteed',
      label: 'Guaranteed',
      value: revenue.guaranteed,
      share: guaranteedShare,
      color: 'var(--guaranteed)',
    },
    {
      key: 'programmatic',
      label: 'Programmatic',
      value: revenue.programmatic,
      share: 1 - guaranteedShare,
      color: 'var(--programmatic)',
    },
  ];

  let offset = 0;

  return (
    <Panel title="Revenue split" note="Guaranteed versus programmatic, by booked value.">
      <Legend items={legend} />

      <svg
        viewBox={`0 0 100 ${HEIGHT}`}
        preserveAspectRatio="none"
        width="100%"
        height={HEIGHT}
        role="img"
        aria-label={`Guaranteed ${percent(guaranteedShare)} of revenue, programmatic ${percent(1 - guaranteedShare)}`}
      >
        {segments.map((segment, index) => {
          const width = segment.share * 100;
          // Trim all but the last segment so a 2px surface gap shows through.
          const drawn = index < segments.length - 1 ? Math.max(0, width - GAP) : width;
          const x = offset;
          offset += width;

          return (
            <rect
              key={segment.key}
              x={x}
              y={0}
              width={drawn}
              height={HEIGHT}
              rx={2}
              fill={segment.color}
              onMouseMove={(event) =>
                show(event, {
                  title: segment.label,
                  rows: [
                    ['Revenue', money(segment.value)],
                    ['Share', percent(segment.share)],
                  ],
                })
              }
              onMouseLeave={hide}
            />
          );
        })}
      </svg>

      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          marginTop: 8,
          fontSize: 13,
          fontVariantNumeric: 'tabular-nums',
        }}
      >
        <span>
          <strong>{money(revenue.guaranteed)}</strong>{' '}
          <span style={{ color: 'var(--text-muted)' }}>{percent(guaranteedShare)}</span>
        </span>
        <span>
          <span style={{ color: 'var(--text-muted)' }}>{percent(1 - guaranteedShare)}</span>{' '}
          <strong>{money(revenue.programmatic)}</strong>
        </span>
      </div>

      {tooltip}
    </Panel>
  );
}
