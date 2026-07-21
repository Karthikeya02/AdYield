import type { ReactNode } from 'react';
import type { PackagePerformance } from '../types';
import { compact, cpm, money, percent } from '../format';
import { Empty } from './Panel';

/**
 * Package performance.
 *
 * Sell-through is a single ratio against a limit, so each row carries a meter
 * rather than its own chart. The meter track uses the sequential ramp's lightest
 * step, keeping the fill in the same visual family as the heatmap.
 */
export function PackageTable({ packages }: { packages: PackagePerformance[] }): ReactNode {
  if (packages.length === 0) {
    return <Empty message="No packages assembled yet." />;
  }

  const ranked = [...packages].sort((a, b) => b.bundled_price - a.bundled_price).slice(0, 12);

  return (
    <div className="panel-scroll">
      <table>
        <thead>
          <tr>
            <th>Package</th>
            <th>Type</th>
            <th className="num">Impressions</th>
            <th className="num">Blended CPM</th>
            <th className="num">Value</th>
            <th>Sold through</th>
          </tr>
        </thead>
        <tbody>
          {ranked.map((pkg) => {
            const guaranteed = pkg.inventory_type === 'guaranteed';
            const soldThrough = Math.max(0, Math.min(1, pkg.sold_through));

            return (
              <tr key={pkg.package_id}>
                <td
                  style={{
                    maxWidth: 260,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                  }}
                  title={pkg.name}
                >
                  {pkg.name}
                </td>
                <td>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <span
                      className="swatch"
                      style={{
                        background: guaranteed ? 'var(--guaranteed)' : 'var(--programmatic)',
                      }}
                      aria-hidden="true"
                    />
                    {guaranteed ? 'Guaranteed' : 'Programmatic'}
                  </span>
                </td>
                <td className="num">{compact(pkg.packaged_impressions)}</td>
                <td className="num">{cpm(pkg.blended_cpm)}</td>
                <td className="num">{money(pkg.bundled_price)}</td>
                <td>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                    <span
                      className="meter"
                      role="img"
                      aria-label={`${percent(soldThrough, 0)} sold through`}
                    >
                      <span
                        style={{
                          width: `${soldThrough * 100}%`,
                          background: guaranteed ? 'var(--guaranteed)' : 'var(--programmatic)',
                        }}
                      />
                    </span>
                    <span style={{ fontVariantNumeric: 'tabular-nums', color: 'var(--text-secondary)' }}>
                      {percent(soldThrough, 0)}
                    </span>
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
