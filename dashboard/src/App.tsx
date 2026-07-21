import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { useSnapshot } from './useSnapshot';
import type { ConnectionState, Snapshot } from './types';
import { clockTime, compact, money, percent, plain } from './format';
import { KpiRow } from './components/KpiRow';
import { RevenueSplit } from './components/RevenueSplit';
import { TrendChart } from './components/TrendChart';
import { Heatmap } from './components/Heatmap';
import { SegmentPricingTable } from './components/SegmentPricingTable';
import { PackageTable } from './components/PackageTable';
import { DecisionFeed } from './components/DecisionFeed';
import { Empty, Panel } from './components/Panel';

const CONNECTION_LABEL: Record<ConnectionState, string> = {
  connecting: 'Connecting',
  live: 'Live',
  reconnecting: 'Reconnecting',
  offline: 'Offline',
};

function ConnectionBadge({ state, at }: { state: ConnectionState; at?: string }): ReactNode {
  const color =
    state === 'live'
      ? 'var(--status-good)'
      : state === 'offline'
        ? 'var(--status-critical)'
        : 'var(--status-warning)';

  return (
    <span className="badge">
      <span className="dot" style={{ background: color }} aria-hidden="true" />
      {CONNECTION_LABEL[state]}
      {at && state === 'live' ? ` · ${clockTime(at)}` : ''}
    </span>
  );
}

function prefersDark(): boolean {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false;
}

function ThemeToggle(): ReactNode {
  // Seeded from the OS setting so the button offers the mode you are *not* in.
  const [theme, setTheme] = useState<'light' | 'dark'>(() =>
    prefersDark() ? 'dark' : 'light',
  );

  useEffect(() => {
    document.documentElement.dataset['theme'] = theme;
  }, [theme]);

  const next = theme === 'dark' ? 'light' : 'dark';
  return (
    <button type="button" className="toggle" onClick={() => setTheme(next)}>
      {next === 'dark' ? 'Dark' : 'Light'} mode
    </button>
  );
}

export function App(): ReactNode {
  const { snapshot, connection, error } = useSnapshot();

  return (
    <div className="app">
      <header className="masthead">
        <div>
          <h1>AdYield</h1>
          <p className="sub">Ad inventory &amp; yield management</p>
        </div>
        <div className="masthead-right">
          <ConnectionBadge state={connection} {...(snapshot ? { at: snapshot.generated_at } : {})} />
          <ThemeToggle />
        </div>
      </header>

      {snapshot ? <Dashboard snapshot={snapshot} /> : <Loading error={error} />}
    </div>
  );
}

function Loading({ error }: { error: string | null }): ReactNode {
  return (
    <section className="panel">
      <Empty
        message={
          error
            ? `Waiting for the gateway — ${error}`
            : 'Connecting to the gateway and loading the first snapshot…'
        }
      />
    </section>
  );
}

function Dashboard({ snapshot }: { snapshot: Snapshot }): ReactNode {
  const { history, inventory, revenue, optimizer, events } = snapshot;
  const timestamps = history.map((point) => point.t);

  const allocationShare =
    inventory.total_impressions > 0
      ? inventory.guaranteed_capacity / inventory.total_impressions
      : 0;

  return (
    <>
      <KpiRow snapshot={snapshot} />

      <div className="grid">
        <div className="col-5">
          <RevenueSplit revenue={revenue} />
        </div>

        <div className="col-7">
          <Panel
            title="Revenue over time"
            note="Booked value by inventory type. Shown separately from fill rate — the two measures are on different scales."
          >
            <TrendChart
              timestamps={timestamps}
              formatValue={money}
              emptyMessage="Collecting revenue history…"
              series={[
                {
                  key: 'guaranteed',
                  label: 'Guaranteed',
                  color: 'var(--guaranteed)',
                  values: history.map((point) => point.revenue_guaranteed),
                },
                {
                  key: 'programmatic',
                  label: 'Programmatic',
                  color: 'var(--programmatic)',
                  values: history.map((point) => point.revenue_programmatic),
                },
              ]}
            />
          </Panel>
        </div>

        <div className="col-8">
          <Panel
            title="Inventory utilisation"
            note="Fill rate by show and air date. Darker is fuller."
          >
            <Heatmap data={snapshot.heatmap} />
          </Panel>
        </div>

        <div className="col-4">
          <Panel title="Fill rate over time" note="Share of all impressions sold.">
            <TrendChart
              timestamps={timestamps}
              formatValue={(value) => percent(value, 0)}
              unitScale
              emptyMessage="Collecting fill-rate history…"
              series={[
                {
                  key: 'fill',
                  label: 'Fill rate',
                  color: 'var(--seq-500)',
                  values: history.map((point) => point.fill_rate),
                },
              ]}
            />
            <dl
              style={{
                display: 'grid',
                gridTemplateColumns: 'auto auto',
                gap: '4px 12px',
                margin: '14px 0 0',
                fontSize: 12,
              }}
            >
              <dt style={{ color: 'var(--text-secondary)' }}>Capacity held guaranteed</dt>
              <dd style={{ margin: 0, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                {percent(allocationShare, 0)}
              </dd>
              <dt style={{ color: 'var(--text-secondary)' }}>Optimizer sweeps</dt>
              <dd style={{ margin: 0, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                {plain(optimizer.sweeps ?? 0)}
              </dd>
              <dt style={{ color: 'var(--text-secondary)' }}>Events processed</dt>
              <dd style={{ margin: 0, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
                {compact(events['total'] ?? 0)}
              </dd>
            </dl>
          </Panel>
        </div>

        <div className="col-6">
          <Panel
            title="Pricing by segment"
            note="Rate-card baseline with the live demand multiplier applied."
          >
            <SegmentPricingTable segments={snapshot.segments} />
          </Panel>
        </div>

        <div className="col-6">
          <Panel title="Package performance" note="Assembled bundles and their sell-through.">
            <PackageTable packages={snapshot.packages} />
          </Panel>
        </div>

        <div className="col-12">
          <Panel
            title="Yield optimizer decisions"
            note="Recent reallocations between the guaranteed and programmatic buckets, with the expected values behind each."
          >
            <DecisionFeed decisions={snapshot.decisions} />
          </Panel>
        </div>
      </div>
    </>
  );
}
