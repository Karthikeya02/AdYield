/** Mirrors the snapshot assembled by adyield/gateway/snapshot.py. */

export interface InventorySnapshot {
  slot_count: number;
  total_impressions: number;
  sold_impressions: number;
  fill_rate: number;
  guaranteed_capacity: number;
  programmatic_capacity: number;
  sold_guaranteed: number;
  sold_programmatic: number;
}

export interface RevenueSnapshot {
  guaranteed: number;
  programmatic: number;
  total: number;
  orders_confirmed: number;
  orders_rejected: number;
  impressions_booked: number;
}

export interface HeatmapCell {
  show_id: string;
  date: string;
  slots: number;
  total_impressions: number;
  sold_impressions: number;
  sold_guaranteed: number;
  sold_programmatic: number;
  fill_rate: number;
}

export interface Heatmap {
  shows: string[];
  dates: string[];
  cells: HeatmapCell[];
}

export interface SegmentPricing {
  segment: string;
  device_type: string;
  region: string;
  content_category: string;
  base_cpm: number;
  guaranteed_cpm: number;
  programmatic_cpm: number;
  demand_multiplier: number;
  fill_rate: number;
  impressions_per_hour: number;
  floor_cpm: number;
  ceiling_cpm: number;
}

export interface PackagePerformance {
  package_id: string;
  name: string;
  inventory_type: string;
  packaged_impressions: number;
  sellable_impressions: number;
  sold_through: number;
  blended_cpm: number;
  bundled_price: number;
}

export type AllocationDirection = 'to_guaranteed' | 'to_programmatic' | 'hold';

export interface Decision {
  slot_id: string;
  previous_guaranteed: number;
  new_guaranteed: number;
  delta: number;
  direction: AllocationDirection;
  expected_revenue_guaranteed: number;
  expected_revenue_programmatic: number;
  fill_probability: number;
  urgency: number;
  applied: boolean;
  decided_at: string;
}

export interface OptimizerStats {
  sweeps?: number;
  moves_applied?: number;
  impressions_shifted?: number;
  interval_seconds?: number;
}

export interface HistoryPoint {
  t: string;
  fill_rate: number;
  revenue_guaranteed: number;
  revenue_programmatic: number;
}

export interface Snapshot {
  generated_at: string;
  inventory: InventorySnapshot;
  revenue: RevenueSnapshot;
  heatmap: Heatmap;
  segments: SegmentPricing[];
  packages: PackagePerformance[];
  decisions: Decision[];
  optimizer: OptimizerStats;
  events: Record<string, number>;
  history: HistoryPoint[];
}

export type ConnectionState = 'connecting' | 'live' | 'reconnecting' | 'offline';
