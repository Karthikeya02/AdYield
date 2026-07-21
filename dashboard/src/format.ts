const COMPACT = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 });
const PLAIN = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
const TIME = new Intl.DateTimeFormat('en-US', { hour: '2-digit', minute: '2-digit', hour12: false });

export function compact(value: number): string {
  return COMPACT.format(value);
}

export function plain(value: number): string {
  return PLAIN.format(value);
}

export function money(value: number): string {
  if (Math.abs(value) >= 1000) return `$${COMPACT.format(value)}`;
  return `$${value.toFixed(2)}`;
}

export function cpm(value: number): string {
  return `$${value.toFixed(2)}`;
}

export function percent(fraction: number, digits = 1): string {
  return `${(fraction * 100).toFixed(digits)}%`;
}

export function clockTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '—' : TIME.format(date);
}

/** "ctv|us-east|sports" -> "CTV · us-east · sports" */
export function segmentLabel(segment: string): string {
  const [device = '', region = '', category = ''] = segment.split('|');
  return [device.toUpperCase(), region, category].filter(Boolean).join(' · ');
}

export function showLabel(showId: string): string {
  return showId.replace(/^show-/, '').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function shortDate(iso: string): string {
  const [, month = '', day = ''] = iso.split('-');
  return `${month}/${day}`;
}
