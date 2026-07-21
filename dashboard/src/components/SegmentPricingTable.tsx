import type { ReactNode } from 'react';
import type { SegmentPricing } from '../types';
import { compact, cpm, percent, segmentLabel } from '../format';
import { Empty, Legend } from './Panel';
import { useTooltip } from './Tooltip';

const BAR_W = 132;
const BAR_H = 9;
const GAP = 2;

/**
 * CPM per segment, guaranteed against programmatic.
 *
 * Grouped bars share the app-wide pairing — blue is guaranteed, green is
 * programmatic — and the numbers sit beside them, so the comparison survives
 * without colour. Segments are nominal, so both series keep one colour each
 * rather than a value ramp.
 */
export function SegmentPricingTable({ segments }: { segments: SegmentPricing[] }): ReactNode {
  const { tooltip, show, hide } = useTooltip();

  if (segments.length === 0) {
    return <Empty message="No rate cards loaded yet." />;
  }

  const ranked = [...segments]
    .sort((a, b) => b.programmatic_cpm - a.programmatic_cpm)
    .slice(0, 12);
  const maxCpm = Math.max(...ranked.map((s) => Math.max(s.guaranteed_cpm, s.programmatic_cpm)), 1);

  return (
    <>
      <Legend
        items={[
          { label: 'Guaranteed', color: 'var(--guaranteed)' },
          { label: 'Programmatic', color: 'var(--programmatic)' },
        ]}
      />

      <div className="panel-scroll">
        <table>
          <thead>
            <tr>
              <th>Segment</th>
              <th>CPM</th>
              <th className="num">Guar.</th>
              <th className="num">Prog.</th>
              <th className="num">Demand</th>
              <th className="num">Velocity</th>
            </tr>
          </thead>
          <tbody>
            {ranked.map((segment) => {
              const rows: Array<[string, string]> = [
                ['Base CPM', cpm(segment.base_cpm)],
                ['Guaranteed', cpm(segment.guaranteed_cpm)],
                ['Programmatic', cpm(segment.programmatic_cpm)],
                ['Demand multiplier', `${segment.demand_multiplier.toFixed(2)}x`],
                ['Fill rate', percent(segment.fill_rate)],
                ['Velocity', `${compact(segment.impressions_per_hour)}/hr`],
                ['Floor / ceiling', `${cpm(segment.floor_cpm)} – ${cpm(segment.ceiling_cpm)}`],
              ];

              return (
                <tr key={segment.segment}>
                  <td>{segmentLabel(segment.segment)}</td>
                  <td>
                    <svg
                      width={BAR_W}
                      height={BAR_H * 2 + GAP}
                      role="img"
                      aria-label={`Guaranteed ${cpm(segment.guaranteed_cpm)}, programmatic ${cpm(segment.programmatic_cpm)}`}
                      onMouseMove={(event) =>
                        show(event, { title: segmentLabel(segment.segment), rows })
                      }
                      onMouseLeave={hide}
                    >
                      <rect
                        x={0}
                        y={0}
                        width={(segment.guaranteed_cpm / maxCpm) * BAR_W}
                        height={BAR_H}
                        rx={2}
                        fill="var(--guaranteed)"
                      />
                      <rect
                        x={0}
                        y={BAR_H + GAP}
                        width={(segment.programmatic_cpm / maxCpm) * BAR_W}
                        height={BAR_H}
                        rx={2}
                        fill="var(--programmatic)"
                      />
                    </svg>
                  </td>
                  <td className="num">{cpm(segment.guaranteed_cpm)}</td>
                  <td className="num">{cpm(segment.programmatic_cpm)}</td>
                  <td
                    className="num"
                    style={{
                      color:
                        segment.demand_multiplier > 1
                          ? 'var(--text-primary)'
                          : 'var(--text-muted)',
                    }}
                  >
                    {segment.demand_multiplier.toFixed(2)}x
                  </td>
                  <td className="num">{compact(segment.impressions_per_hour)}/hr</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {tooltip}
    </>
  );
}
