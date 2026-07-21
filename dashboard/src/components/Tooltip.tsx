import { useCallback, useState } from 'react';
import type { ReactNode } from 'react';

export interface TooltipContent {
  title: string;
  rows: Array<[string, string]>;
}

interface TooltipState extends TooltipContent {
  x: number;
  y: number;
}

/**
 * Hover layer shared by every chart.
 *
 * Position is tracked in viewport coordinates and rendered `position: fixed`,
 * so a tooltip near the edge of a scrolling panel is never clipped by it.
 */
export function useTooltip(): {
  tooltip: ReactNode;
  show: (event: { clientX: number; clientY: number }, content: TooltipContent) => void;
  hide: () => void;
} {
  const [state, setState] = useState<TooltipState | null>(null);

  const show = useCallback(
    (event: { clientX: number; clientY: number }, content: TooltipContent) => {
      setState({ ...content, x: event.clientX, y: event.clientY });
    },
    [],
  );

  const hide = useCallback(() => setState(null), []);

  const tooltip = state ? <TooltipCard state={state} /> : null;
  return { tooltip, show, hide };
}

function TooltipCard({ state }: { state: TooltipState }): ReactNode {
  // Flip to the left of the cursor when close to the right edge.
  const flip = state.x > window.innerWidth - 280;
  const style = {
    left: flip ? undefined : state.x + 14,
    right: flip ? window.innerWidth - state.x + 14 : undefined,
    top: Math.min(state.y + 14, window.innerHeight - 140),
  };

  return (
    <div className="tooltip" style={style} role="tooltip">
      <div className="tt-title">{state.title}</div>
      <dl>
        {state.rows.map(([label, value]) => (
          <div key={label} style={{ display: 'contents' }}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
