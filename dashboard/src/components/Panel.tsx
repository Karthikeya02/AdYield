import type { ReactNode } from 'react';

interface PanelProps {
  title: string;
  note?: string;
  aside?: ReactNode;
  children: ReactNode;
}

export function Panel({ title, note, aside, children }: PanelProps): ReactNode {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {aside}
      </div>
      {note ? <p className="note">{note}</p> : null}
      {children}
    </section>
  );
}

/** Legend for multi-series charts — identity is never carried by colour alone. */
export function Legend({ items }: { items: Array<{ label: string; color: string }> }): ReactNode {
  return (
    <ul className="legend">
      {items.map((item) => (
        <li key={item.label}>
          <span className="swatch" style={{ background: item.color }} aria-hidden="true" />
          {item.label}
        </li>
      ))}
    </ul>
  );
}

export function Empty({ message }: { message: string }): ReactNode {
  return <p className="empty">{message}</p>;
}
