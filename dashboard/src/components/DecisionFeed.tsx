import type { ReactNode } from 'react';
import type { Decision } from '../types';
import { clockTime, compact, money, percent } from '../format';
import { Empty } from './Panel';

/**
 * What the Yield Optimizer just did, and why.
 *
 * Direction is carried by an arrow and a word as well as colour, so it never
 * depends on hue alone — and the two expected-value figures behind each move are
 * shown, because the decision is only interesting with its reasoning attached.
 */
export function DecisionFeed({ decisions }: { decisions: Decision[] }): ReactNode {
  if (decisions.length === 0) {
    return <Empty message="The optimizer has not moved any inventory yet." />;
  }

  const moves = decisions.filter((d) => d.delta !== 0).slice(0, 10);
  if (moves.length === 0) {
    return <Empty message="Allocation is balanced — no moves in the last sweep." />;
  }

  return (
    <div className="panel-scroll">
      <table>
        <thead>
          <tr>
            <th>Time</th>
            <th>Move</th>
            <th className="num">Impressions</th>
            <th className="num">EV guaranteed</th>
            <th className="num">EV programmatic</th>
            <th className="num">Fill prob.</th>
            <th className="num">Urgency</th>
          </tr>
        </thead>
        <tbody>
          {moves.map((decision) => {
            const toProgrammatic = decision.direction === 'to_programmatic';
            const color = toProgrammatic ? 'var(--programmatic)' : 'var(--guaranteed)';

            return (
              <tr key={`${decision.slot_id}-${decision.decided_at}`}>
                <td style={{ color: 'var(--text-muted)' }}>{clockTime(decision.decided_at)}</td>
                <td>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <span aria-hidden="true" style={{ color }}>
                      {toProgrammatic ? '→' : '←'}
                    </span>
                    {toProgrammatic ? 'To programmatic' : 'To guaranteed'}
                  </span>
                </td>
                <td className="num">{compact(Math.abs(decision.delta))}</td>
                <td className="num">{money(decision.expected_revenue_guaranteed)}</td>
                <td className="num">{money(decision.expected_revenue_programmatic)}</td>
                <td className="num">{percent(decision.fill_probability, 0)}</td>
                <td className="num">{percent(decision.urgency, 0)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
