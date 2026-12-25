export type LeadStage =
  | 'new'
  | 'contacted'
  | 'qualified'
  | 'booked'
  | 'completed'
  | 'won'
  | 'lost';

export const STAGE_LABELS: Record<LeadStage, string> = {
  new: 'New',
  contacted: 'Contacted',
  qualified: 'Qualified',
  booked: 'Booked',
  completed: 'Completed',
  won: 'Won',
  lost: 'Lost',
};

export const ORDERED_STAGES: LeadStage[] = [
  'new',
  'contacted',
  'qualified',
  'booked',
  'completed',
  'won',
  'lost',
];

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: 'admin' | 'staff';
  is_active: boolean;
}

export interface Lead {
  id: string;
  phone_e164: string;
  name: string | null;
  email: string | null;
  preferred_language: string;
  requirement: string | null;
  stage: LeadStage;
  source: string;
  notes: string | null;
  consent_recorded: boolean;
  consent_at: string | null;
  erased_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Call {
  id: string;
  lead_id: string | null;
  provider: string;
  provider_call_uuid: string | null;
  direction: string;
  from_phone: string;
  to_phone: string;
  status: 'in_progress' | 'completed' | 'missed' | 'failed' | 'transferred';
  language_detected: string | null;
  duration_seconds: number | null;
  summary: string | null;
  outcome: string | null;
  stuck_count: number;
  transferred_to: string | null;
  error_message: string | null;
  estimated_cost_inr: number | null;
  started_at: string;
  ended_at: string | null;
}

export interface Transcript {
  id: string;
  call_id: string;
  seq: number;
  speaker: 'caller' | 'agent' | 'system' | 'tool';
  text: string;
  language: string | null;
  latency_ms: number | null;
  created_at: string;
}

export interface CallDetail extends Call {
  transcripts: Transcript[];
  lead: Lead | null;
}

export interface Service {
  id: string;
  code: string;
  name: string;
  description: string | null;
  duration_minutes: number;
  price_inr: number | null;
  is_active: boolean;
}

export interface SlotOption {
  starts_at: string;
  ends_at: string;
  label_local: string;
}

export interface CalendarStatus {
  provider: string;
  calendar_id: string;
  timezone: string;
  configured: boolean;
  email_provider: string;
}

export interface Appointment {
  id: string;
  lead_id: string;
  call_id: string | null;
  service_id: string | null;
  starts_at: string;
  ends_at: string;
  attendee_email: string;
  status: 'pending' | 'confirmed' | 'calendar_failed' | 'cancelled' | 'completed';
  google_event_id: string | null;
  calendar_error: string | null;
  email_status: 'pending' | 'sent' | 'failed';
  email_error: string | null;
  created_at: string;
  lead_name?: string | null;
  lead_phone?: string | null;
  service_name?: string | null;
}

export interface StageHistory {
  id: string;
  from_stage: LeadStage | null;
  to_stage: LeadStage;
  changed_by_type: string;
  reason: string | null;
  created_at: string;
}

export interface FollowUp {
  id: string;
  lead_id: string | null;
  call_id: string | null;
  appointment_id: string | null;
  reason: string;
  notes: string | null;
  due_at: string | null;
  status: 'open' | 'in_progress' | 'done' | 'cancelled';
  created_at: string;
}

export interface LeadDetail extends Lead {
  calls: Call[];
  appointments: Appointment[];
  stage_history: StageHistory[];
  follow_ups: FollowUp[];
}

export interface PipelineColumn {
  stage: LeadStage;
  count: number;
  leads: Lead[];
}

export interface DashboardSummary {
  total_leads: number;
  calls_today: number;
  upcoming_bookings: number;
  missed_or_failed_calls: number;
  open_follow_ups: number;
  columns: PipelineColumn[];
}

export interface ChatResponse {
  session_id: string;
  call_id: string;
  lead_id: string;
  reply: string;
  language: string;
  state: string;
  stuck_count: number;
  handover_triggered: boolean;
  appointment: Appointment | null;
  lead_stage: LeadStage;
}
