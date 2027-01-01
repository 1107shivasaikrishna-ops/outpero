import type {
  Appointment,
  CalendarStatus,
  Call,
  CallDetail,
  ChatResponse,
  DashboardSummary,
  FollowUp,
  Lead,
  LeadDetail,
  LeadStage,
  Service,
  SlotOption,
  User,
} from './types';

const API_BASE = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '') ?? '';
const TOKEN_KEY = 'aicaller_access_token';

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

const RETRYABLE_STATUSES = new Set([502, 503, 504]);
const GET_RETRY_DELAYS_MS = [400, 900, 1600];

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((init.headers as Record<string, string>) || {}),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const method = (init.method ?? 'GET').toUpperCase();
  const maxAttempts = method === 'GET' ? GET_RETRY_DELAYS_MS.length + 1 : 1;

  let resp: Response | undefined;
  let lastNetworkError: unknown;

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      resp = await fetch(`${API_BASE}${path}`, {
        ...init,
        headers,
        credentials: 'include',
      });
      if (!RETRYABLE_STATUSES.has(resp.status) || attempt === maxAttempts - 1) {
        break;
      }
    } catch (err) {
      lastNetworkError = err;
      if (attempt === maxAttempts - 1) {
        throw new Error(
          'Unable to reach the backend server. Please verify the API is running and try again.'
        );
      }
    }
    await sleep(GET_RETRY_DELAYS_MS[attempt]);
  }

  if (!resp) {
    throw lastNetworkError instanceof Error
      ? lastNetworkError
      : new Error('Unable to reach the backend server.');
  }

  if (resp.status === 401 && path !== '/api/auth/login') {
    setToken(null);
    window.dispatchEvent(new Event('auth:unauthorized'));
  }
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Request failed');
  }
  return resp.json() as Promise<T>;
}

export const api = {
  async login(email: string, password: string): Promise<{ access_token: string; user: User }> {
    const data = await request<{ access_token: string; user: User }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
    setToken(data.access_token);
    return data;
  },
  signup: (full_name: string, email: string, password: string) =>
    request<User>('/api/auth/signup', {
      method: 'POST',
      body: JSON.stringify({ full_name, email, password }),
    }),
  pendingUsers: () => request<User[]>('/api/auth/users/pending'),
  approveUser: (id: string) =>
    request<User>(`/api/auth/users/${id}/approve`, { method: 'POST' }),
  rejectUser: (id: string) =>
    request<void>(`/api/auth/users/${id}/reject`, { method: 'DELETE' }),
  async logout(): Promise<void> {
    await request('/api/auth/logout', { method: 'POST' }).catch(() => undefined);
    setToken(null);
  },
  me: () => request<User>('/api/auth/me'),
  pipeline: () => request<DashboardSummary>('/api/dashboard/pipeline'),
  leadDetail: (id: string) => request<LeadDetail>(`/api/leads/${id}`),
  changeLeadStage: (id: string, to_stage: LeadStage, reason?: string) =>
    request<Lead>(`/api/leads/${id}/stage`, {
      method: 'POST',
      body: JSON.stringify({ to_stage, reason }),
    }),
  eraseLead: (id: string) => request<Lead>(`/api/leads/${id}/erase`, { method: 'DELETE' }),
  calls: (missedOrFailed = false) =>
    request<Call[]>(`/api/calls?missed_or_failed=${missedOrFailed}`),
  callDetail: (id: string) => request<CallDetail>(`/api/calls/${id}`),
  updateCallStatus: (id: string, status: Call['status']) =>
    request<Call>(`/api/calls/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    }),
  initiateOutboundCall: (payload: {
    lead_id?: string;
    phone?: string;
    consent_confirmed?: boolean;
    preferred_language?: string;
    reason?: string;
  }) =>
    request<Call>('/api/calls/outbound', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  appointments: (upcomingOnly = true) =>
    request<Appointment[]>(`/api/appointments?upcoming_only=${upcomingOnly}`),
  appointmentsFiltered: (params: { status?: string; service_id?: string; q?: string }) => {
    const qs = new URLSearchParams();
    if (params.status) qs.set('status', params.status);
    if (params.service_id) qs.set('service_id', params.service_id);
    if (params.q) qs.set('q', params.q);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<Appointment[]>(`/api/appointments${suffix}`);
  },
  calendarStatus: () => request<CalendarStatus>('/api/appointments/calendar-status'),
  services: () => request<Service[]>('/api/services'),
  availability: (preferredDate?: string, serviceId?: string, limit = 12) => {
    const qs = new URLSearchParams({ limit: String(limit) });
    if (preferredDate) qs.set('preferred_date', preferredDate);
    if (serviceId) qs.set('service_id', serviceId);
    return request<SlotOption[]>(`/api/appointments/availability?${qs.toString()}`);
  },
  rescheduleAppointment: (id: string, starts_at: string, ends_at?: string) =>
    request<Appointment>(`/api/appointments/${id}/reschedule`, {
      method: 'POST',
      body: JSON.stringify({ starts_at, ends_at }),
    }),
  retryAppointmentSync: (id: string) =>
    request<Appointment>(`/api/appointments/${id}/retry-sync`, { method: 'POST' }),
  cancelAppointment: (id: string) =>
    request<Appointment>(`/api/appointments/${id}/cancel`, { method: 'POST' }),
  publicServices: () => request<Service[]>('/api/public/services'),
  publicAvailability: (preferredDate?: string, serviceId?: string, limit = 16) => {
    const qs = new URLSearchParams({ limit: String(limit) });
    if (preferredDate) qs.set('preferred_date', preferredDate);
    if (serviceId) qs.set('service_id', serviceId);
    return request<SlotOption[]>(`/api/public/availability?${qs.toString()}`);
  },
  publicBook: (payload: {
    name: string;
    phone: string;
    email: string;
    service_id?: string;
    starts_at: string;
    ends_at?: string;
    preferred_language: string;
    consent_confirmed: boolean;
    booking_attempt_id?: string;
  }) =>
    request<{ appointment_id: string; status: string; email_status: string; message: string }>(
      '/api/public/book',
      { method: 'POST', body: JSON.stringify(payload) }
    ),
  updateFollowUp: (id: string, status: FollowUp['status']) =>
    request<FollowUp>(`/api/follow-ups/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    }),
  chatStart: (phone: string, language?: string) =>
    request<ChatResponse>('/api/chat/start', {
      method: 'POST',
      body: JSON.stringify({ phone, language: language || undefined }),
    }),
  chatMessage: (session_id: string, message: string) =>
    request<ChatResponse>('/api/chat/message', {
      method: 'POST',
      body: JSON.stringify({ session_id, message }),
    }),
  chatEnd: (session_id: string) =>
    request<{ status: string }>(`/api/chat/${session_id}/end`, { method: 'POST' }),
  providerStatus: () =>
    request<Array<{ name: string; provider: string; status: string; detail: string }>>(
      '/api/agent-lab/providers'
    ),
  labScenarios: () =>
    request<Array<{ id: string; category: string; name: string; description: string }>>(
      '/api/agent-lab/scenarios'
    ),
  runLabScenarios: (scenario_id?: string) =>
    request<
      Array<{
        id: string;
        category: string;
        name: string;
        passed: boolean;
        duration_ms: number;
        final_state: string;
        lead_stage: string;
        appointment_status: string | null;
        email_status: string | null;
        error: string | null;
        transcript: Array<{ role: string; content: string }>;
      }>
    >('/api/agent-lab/run', {
      method: 'POST',
      body: JSON.stringify(scenario_id ? { scenario_id } : {}),
    }),
};

export function formatIST(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}
