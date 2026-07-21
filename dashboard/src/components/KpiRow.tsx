import type { ReactNode } from 'react';
import type { Snapshot } from '../types';
import { compact, money, percent, plain } from '../format';

interface TileProps {
  label: string;
  value: string;
  caption?: string;
  hero?: boolean;
}

function Tile({ label, value, caption, hero = false }: TileProps): ReactNode {
  return (
    <div className={hero ? 'tile hero' : 'tile'}>
      <p className="label">{label}</p>
      <p className="value">{value}</p>
      {caption ? <p className="caption">{caption}</p> : null}
    </div>
  );
}

/**
 * The headline numbers.
 *
 * These are single current values, so they are stat tiles rather than charts —
 * a one-bar bar chart would say less and take more room.
 */
export function KpiRow({ snapshot }: { snapshot: Snapshot }): ReactNode {
  const { revenue, inventory, optimizer } = snapshot;
  const attempted = revenue.orders_confirmed + revenue.orders_rejected;
  const winRate = attempted > 0 ? revenue.orders_confirmed / attempted : 0;

  return (
    <div className="kpi-row">
      <Tile
        label="Booked revenue"
        value={money(revenue.total)}
        caption={`${plain(revenue.orders_confirmed)} confirmed orders`}
        hero
      />
      <Tile
        label="Fill rate"
        value={percent(inventory.fill_rate)}
        caption={`${compact(inventory.sold_impressions)} of ${compact(inventory.total_impressions)} impressions`}
      />
      <Tile
        label="Slots under management"
        value={plain(inventory.slot_count)}
        caption={`${compact(inventory.guaranteed_capacity)} guaranteed / ${compact(inventory.programmatic_capacity)} programmatic`}
      />
      <Tile
        label="Order win rate"
        value={percent(winRate, 0)}
        caption={`${plain(revenue.orders_rejected)} rejected on availability`}
      />
      <Tile
        label="Impressions reallocated"
        value={compact(optimizer.impressions_shifted ?? 0)}
        caption={`${plain(optimizer.moves_applied ?? 0)} optimizer moves applied`}
      />
    </div>
  );
}
