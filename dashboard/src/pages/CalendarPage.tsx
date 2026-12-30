import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  CalendarDays,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  ExternalLink,
  Mail,
  Phone,
  PhoneOutgoing,
  RefreshCw,
  Search,
  X,
  XCircle,
} from 'lucide-react';
import { api, formatIST } from '../api';
import type { Appointment, CalendarStatus, Service } from '../types';

type ViewMode = 'week' | 'day' | 'month' | 'agenda';

const START_HOUR = 8;
const END_HOUR = 20;
const HOUR_HEIGHT = 56;

const STATUS_BADGE: Record<Appointment['status'], string> = {
  confirmed: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  pending: 'bg-amber-50 text-amber-700 border-amber-200',
  calendar_failed: 'bg-rose-50 text-rose-700 border-rose-200',
  cancelled: 'bg-slate-100 text-slate-500 border-slate-200 line-through',
  completed: 'bg-violet-50 text-violet-700 border-violet-200',
};

const BLOCK_STYLE: Record<Appointment['status'], string> = {
  confirmed: 'bg-emerald-50/95 border-l-4 border-emerald-500 text-emerald-950 border-t border-r border-b border-emerald-200',
  pending: 'bg-amber-50/95 border-l-4 border-amber-500 text-amber-950 border-t border-r border-b border-amber-200',
  calendar_failed: 'bg-rose-50/95 border-l-4 border-rose-500 text-rose-950 border-t border-r border-b border-rose-200',
  cancelled: 'bg-slate-100/90 border-l-4 border-slate-400 text-slate-500 border-t border-r border-b border-slate-200 line-through',
  completed: 'bg-violet-50/95 border-l-4 border-violet-500 text-violet-950 border-t border-r border-b border-violet-200',
};

function toDateKeyIST(isoOrDate: string | Date): string {
  const d = typeof isoOrDate === 'string' ? new Date(isoOrDate) : isoOrDate;
  return d.toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' });
}

function getMinutesFromStartOfDayIST(iso: string): number {
  const d = new Date(iso);
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(d);
  const h = Number(parts.find((p) => p.type === 'hour')?.value ?? '0');
  const m = Number(parts.find((p) => p.type === 'minute')?.value ?? '0');
  return h * 60 + m;
}

function formatTimeShortIST(iso: string): string {
  return new Date(iso).toLocaleTimeString('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function CalendarPage() {
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [services, setServices] = useState<Service[]>([]);
  const [calStatus, setCalStatus] = useState<CalendarStatus | null>(null);
  const [view, setView] = useState<ViewMode>('week');
  const [anchorDate, setAnchorDate] = useState(() => new Date());
  const [statusFilter, setStatusFilter] = useState('');
  const [serviceFilter, setServiceFilter] = useState('');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<Appointment | null>(null);
  const [rescheduleAt, setRescheduleAt] = useState('');
  const [busyAction, setBusyAction] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [loading, setLoading] = useState(true);

  async function load() {
    setLoading(true);
    setError('');
    try {
      const [appts, svcs, cs] = await Promise.all([
        api.appointmentsFiltered({
          status: statusFilter || undefined,
          service_id: serviceFilter || undefined,
          q: search.trim() || undefined,
        }),
        api.services(),
        api.calendarStatus(),
      ]);
      setAppointments(appts);
      setServices(svcs);
      setCalStatus(cs);
      if (selected) {
        const refreshed = appts.find((a) => a.id === selected.id) || null;
        setSelected(refreshed);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load appointments');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, [statusFilter, serviceFilter]);

  const stats = useMemo(() => {
    const total = appointments.length;
    const confirmed = appointments.filter((a) => a.status === 'confirmed').length;
    const pending = appointments.filter((a) => a.status === 'pending').length;
    const cancelled = appointments.filter((a) => a.status === 'cancelled' || a.status === 'calendar_failed').length;
    return { total, confirmed, pending, cancelled };
  }, [appointments]);

  const byDay = useMemo(() => {
    const map = new Map<string, Appointment[]>();
    for (const appt of appointments) {
      const key = toDateKeyIST(appt.starts_at);
      const list = map.get(key) || [];
      list.push(appt);
      map.set(key, list);
    }
    return map;
  }, [appointments]);

  const todayKey = toDateKeyIST(new Date());
  const dayKey = toDateKeyIST(anchorDate);

  const weekDays = useMemo(() => {
    const start = new Date(anchorDate);
    start.setDate(start.getDate() - start.getDay());
    return Array.from({ length: 7 }, (_, i) => {
      const d = new Date(start);
      d.setDate(start.getDate() + i);
      return { date: d, key: toDateKeyIST(d) };
    });
  }, [anchorDate]);

  const monthCells = useMemo(() => {
    const y = anchorDate.getFullYear();
    const m = anchorDate.getMonth();
    const first = new Date(y, m, 1);
    const startOffset = first.getDay();
    const daysInMonth = new Date(y, m + 1, 0).getDate();
    const cells: Array<{ date: Date | null; key: string }> = [];
    for (let i = 0; i < startOffset; i++) cells.push({ date: null, key: `pad-${i}` });
    for (let d = 1; d <= daysInMonth; d++) {
      const dt = new Date(y, m, d);
      cells.push({ date: dt, key: toDateKeyIST(dt) });
    }
    return cells;
  }, [anchorDate]);

  const hours = Array.from({ length: END_HOUR - START_HOUR + 1 }, (_, i) => START_HOUR + i);

  function stepPeriod(dir: -1 | 1) {
    const next = new Date(anchorDate);
    if (view === 'month') next.setMonth(next.getMonth() + dir);
    else if (view === 'week') next.setDate(next.getDate() + dir * 7);
    else next.setDate(next.getDate() + dir);
    setAnchorDate(next);
  }

  async function handleReschedule(id: string) {
    if (!rescheduleAt) return;
    setBusyAction(true);
    setError('');
    setNotice('');
    try {
      const updated = await api.rescheduleAppointment(id, new Date(rescheduleAt).toISOString());
      setSelected(updated);
      setRescheduleAt('');
      setNotice('Appointment rescheduled.');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reschedule failed');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleCancel(id: string) {
    if (!window.confirm('Cancel this appointment?')) return;
    setBusyAction(true);
    setError('');
    setNotice('');
    try {
      const updated = await api.cancelAppointment(id);
      setSelected(updated);
      setNotice('Appointment cancelled.');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Cancel failed');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleRetrySync(id: string) {
    setBusyAction(true);
    setError('');
    setNotice('');
    try {
      const updated = await api.retryAppointmentSync(id);
      setSelected(updated);
      setNotice('Calendar/email sync retried.');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Retry sync failed');
    } finally {
      setBusyAction(false);
    }
  }

  async function handleCallCustomer(appt: Appointment) {
    const confirmed = window.confirm(
      `Confirm that ${appt.lead_name || appt.lead_phone} has given explicit consent to receive an outbound AI call?`
    );
    if (!confirmed) return;
    setBusyAction(true);
    setError('');
    setNotice('');
    try {
      const call = await api.initiateOutboundCall({
        lead_id: appt.lead_id,
        consent_confirmed: confirmed,
        reason: `Follow-up for ${appt.service_name || 'appointment'}`,
      });
      setNotice(`Outbound call initiated (${call.provider}: ${call.status}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Outbound call failed');
    } finally {
      setBusyAction(false);
    }
  }

  return (
    <div className="space-y-4">
      {/* Top Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Appointments</h1>
          <p className="text-xs text-slate-500">
            {calStatus ? `Timezone: ${calStatus.timezone} · Calendar: ${calStatus.provider} · Email: ${calStatus.email_provider}` : 'Loading calendar status...'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link
            to="/book"
            target="_blank"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-violet-200 bg-violet-50 text-violet-700 text-xs font-medium hover:bg-violet-100"
          >
            <ExternalLink className="w-3.5 h-3.5" />
            Booking Page
          </Link>
          <button
            onClick={() => void load()}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 text-xs font-medium hover:bg-slate-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Statistics Cards (live from backend) */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <StatCard label="Total Appointments" value={stats.total} icon={CalendarDays} color="text-violet-600 bg-violet-50" />
        <StatCard label="Confirmed" value={stats.confirmed} icon={CheckCircle2} color="text-emerald-600 bg-emerald-50" />
        <StatCard label="Pending" value={stats.pending} icon={Clock} color="text-amber-600 bg-amber-50" />
        <StatCard label="Cancelled / Sync Error" value={stats.cancelled} icon={XCircle} color="text-rose-600 bg-rose-50" />
      </div>

      {error && <div className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs">{error}</div>}
      {notice && <div className="p-2.5 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-700 text-xs">{notice}</div>}

      {/* Controls Bar */}
      <div className="bg-white rounded-xl border border-slate-200 p-3 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex items-center gap-1.5">
          <button
            onClick={() => setAnchorDate(new Date())}
            className="px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Today
          </button>
          <button onClick={() => stepPeriod(-1)} className="p-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50">
            <ChevronLeft className="w-4 h-4" />
          </button>
          <button onClick={() => stepPeriod(1)} className="p-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50">
            <ChevronRight className="w-4 h-4" />
          </button>
          <span className="ml-2 text-sm font-semibold text-slate-800">
            {anchorDate.toLocaleDateString('en-IN', { month: 'long', year: 'numeric', timeZone: 'Asia/Kolkata' })}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void load();
              }}
              placeholder="Search name or phone..."
              className="pl-8 pr-2.5 py-1.5 border border-slate-200 rounded-lg text-xs outline-none focus:ring-2 focus:ring-violet-500"
            />
          </div>
          <select
            value={serviceFilter}
            onChange={(e) => setServiceFilter(e.target.value)}
            className="px-2.5 py-1.5 border border-slate-200 rounded-lg text-xs bg-white text-slate-700"
          >
            <option value="">All Services</option>
            {services.map((s) => (
              <option key={s.id} value={s.id}>{s.name}</option>
            ))}
          </select>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-2.5 py-1.5 border border-slate-200 rounded-lg text-xs bg-white text-slate-700"
          >
            <option value="">All Statuses</option>
            <option value="confirmed">Confirmed</option>
            <option value="pending">Pending</option>
            <option value="calendar_failed">Sync Error</option>
            <option value="cancelled">Cancelled</option>
          </select>
          <div className="flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-xs font-medium">
            {(['day', 'week', 'month', 'agenda'] as ViewMode[]).map((m) => (
              <button
                key={m}
                onClick={() => setView(m)}
                className={`px-2.5 py-1 rounded-md capitalize transition ${
                  view === m ? 'bg-violet-600 text-white shadow-sm' : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {m}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Main Split: Calendar + Right Details Panel */}
      <div className="flex flex-col xl:flex-row gap-4 items-start">
        <div className="flex-1 min-w-0 w-full">
          {/* WEEK TIME-GRID */}
          {view === 'week' && (
            <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
              <div className="overflow-x-auto">
                <div className="min-w-[780px]">
                  <div className="grid grid-cols-[64px_repeat(7,1fr)] border-b border-slate-200 bg-slate-50/70">
                    <div className="p-2 text-[10px] font-medium text-slate-400 text-center self-center">IST</div>
                    {weekDays.map((d) => {
                      const isToday = d.key === todayKey;
                      return (
                        <div key={d.key} className="py-2 px-1 text-center border-l border-slate-100">
                          <div className="text-[11px] text-slate-500 uppercase">
                            {d.date.toLocaleDateString('en-IN', { weekday: 'short', timeZone: 'Asia/Kolkata' })}
                          </div>
                          <div
                            className={`mt-0.5 inline-flex items-center justify-center w-7 h-7 rounded-full text-xs font-bold ${
                              isToday ? 'bg-violet-600 text-white' : 'text-slate-800'
                            }`}
                          >
                            {d.date.getDate()}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  <div className="relative overflow-y-auto max-h-[600px]">
                    <div className="grid grid-cols-[64px_repeat(7,1fr)]">
                      {/* Time axis */}
                      <div className="bg-white">
                        {hours.map((h) => (
                          <div
                            key={h}
                            style={{ height: `${HOUR_HEIGHT}px` }}
                            className="pr-2 pt-1 text-right text-[10px] text-slate-400 border-b border-slate-100"
                          >
                            {String(h).padStart(2, '0')}:00
                          </div>
                        ))}
                      </div>

                      {/* Day columns */}
                      {weekDays.map((d) => {
                        const dayItems = byDay.get(d.key) || [];
                        return (
                          <div key={d.key} className="relative border-l border-slate-100 bg-white">
                            {hours.map((h) => (
                              <div key={h} style={{ height: `${HOUR_HEIGHT}px` }} className="border-b border-slate-100" />
                            ))}
                            {dayItems.map((appt, idx) => {
                              const startMin = getMinutesFromStartOfDayIST(appt.starts_at);
                              const endMin = getMinutesFromStartOfDayIST(appt.ends_at);
                              const clampedStart = Math.max(startMin, START_HOUR * 60);
                              const clampedEnd = Math.max(clampedStart + 25, Math.min(endMin, (END_HOUR + 1) * 60));
                              const top = ((clampedStart - START_HOUR * 60) / 60) * HOUR_HEIGHT;
                              const height = Math.max(28, ((clampedEnd - clampedStart) / 60) * HOUR_HEIGHT);
                              const offsetLeft = dayItems.length > 1 ? (idx % 2) * 8 : 0;
                              return (
                                <button
                                  key={appt.id}
                                  onClick={() => setSelected(appt)}
                                  style={{
                                    top: `${top}px`,
                                    height: `${height}px`,
                                    left: `${4 + offsetLeft}px`,
                                    right: '4px',
                                  }}
                                  className={`absolute rounded-lg px-2 py-1 text-left overflow-hidden shadow-sm transition hover:z-20 hover:ring-2 hover:ring-violet-400 ${BLOCK_STYLE[appt.status]} ${
                                    selected?.id === appt.id ? 'ring-2 ring-violet-600 z-20' : 'z-10'
                                  }`}
                                >
                                  <div className="text-[11px] font-semibold truncate">
                                    {appt.lead_name || appt.attendee_email}
                                  </div>
                                  <div className="text-[10px] opacity-80 truncate">
                                    {appt.service_name || 'Consultation'} · {formatTimeShortIST(appt.starts_at)}
                                  </div>
                                </button>
                              );
                            })}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* DAY VIEW */}
          {view === 'day' && (
            <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-2.5">
              <h2 className="text-sm font-semibold text-slate-800 mb-2">
                {anchorDate.toLocaleDateString('en-IN', { dateStyle: 'full', timeZone: 'Asia/Kolkata' })}
              </h2>
              {(byDay.get(dayKey) || []).length === 0 ? (
                <p className="text-sm text-slate-400 py-8 text-center">No appointments scheduled for this day.</p>
              ) : (
                (byDay.get(dayKey) || []).map((a) => (
                  <button
                    key={a.id}
                    onClick={() => setSelected(a)}
                    className={`w-full text-left p-3 rounded-lg flex items-center justify-between ${BLOCK_STYLE[a.status]}`}
                  >
                    <div>
                      <div className="text-sm font-semibold">{a.lead_name || a.attendee_email}</div>
                      <div className="text-xs opacity-80">
                        {a.service_name || 'Consultation'} · {formatTimeShortIST(a.starts_at)} – {formatTimeShortIST(a.ends_at)}
                      </div>
                    </div>
                    <span className="text-[11px] font-semibold uppercase">{a.status}</span>
                  </button>
                ))
              )}
            </div>
          )}

          {/* MONTH VIEW */}
          {view === 'month' && (
            <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
              <div className="grid grid-cols-7 bg-slate-50 border-b border-slate-200 text-[11px] font-semibold text-slate-500 text-center py-2">
                {['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map((d) => <div key={d}>{d}</div>)}
              </div>
              <div className="grid grid-cols-7 divide-x divide-y divide-slate-100">
                {monthCells.map((cell) => {
                  const items = cell.date ? (byDay.get(cell.key) || []) : [];
                  return (
                    <div key={cell.key} className={`min-h-[96px] p-1.5 ${cell.date ? 'bg-white' : 'bg-slate-50/70'}`}>
                      {cell.date && (
                        <>
                          <div className={`text-xs mb-1 ${cell.key === todayKey ? 'text-violet-600 font-bold' : 'text-slate-600'}`}>
                            {cell.date.getDate()}
                          </div>
                          <div className="space-y-1">
                            {items.slice(0, 3).map((a) => (
                              <button
                                key={a.id}
                                onClick={() => setSelected(a)}
                                className={`w-full text-left text-[10px] px-1.5 py-0.5 rounded border truncate ${STATUS_BADGE[a.status]}`}
                              >
                                {formatTimeShortIST(a.starts_at)} {a.lead_name || a.attendee_email}
                              </button>
                            ))}
                            {items.length > 3 && <div className="text-[10px] text-slate-400">+{items.length - 3} more</div>}
                          </div>
                        </>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* AGENDA VIEW */}
          {view === 'agenda' && (
            <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 text-slate-500 uppercase border-b border-slate-200">
                  <tr>
                    <th className="text-left px-4 py-2.5">Date &amp; Time (IST)</th>
                    <th className="text-left px-4 py-2.5">Customer</th>
                    <th className="text-left px-4 py-2.5">Service</th>
                    <th className="text-left px-4 py-2.5">Status</th>
                    <th className="text-left px-4 py-2.5">Email</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {appointments.length === 0 ? (
                    <tr><td colSpan={5} className="px-4 py-8 text-center text-slate-400">No appointments found.</td></tr>
                  ) : (
                    appointments.map((a) => (
                      <tr
                        key={a.id}
                        onClick={() => setSelected(a)}
                        className={`cursor-pointer hover:bg-slate-50 ${selected?.id === a.id ? 'bg-violet-50/50' : ''}`}
                      >
                        <td className="px-4 py-2.5 font-medium text-slate-800">{formatIST(a.starts_at)}</td>
                        <td className="px-4 py-2.5 text-slate-700">{a.lead_name || a.attendee_email}</td>
                        <td className="px-4 py-2.5 text-slate-600">{a.service_name || 'Consultation'}</td>
                        <td className="px-4 py-2.5">
                          <span className={`px-2 py-0.5 rounded-full border font-medium ${STATUS_BADGE[a.status]}`}>
                            {a.status}
                          </span>
                        </td>
                        <td className="px-4 py-2.5 text-slate-600">{a.email_status}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Right Appointment Details Panel */}
        <aside className="w-full xl:w-80 shrink-0 bg-white rounded-xl border border-slate-200 p-4 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-100 pb-2.5">
            <h2 className="text-sm font-semibold text-slate-900">Appointment Details</h2>
            {selected && (
              <button onClick={() => setSelected(null)} className="p-1 rounded hover:bg-slate-100 text-slate-400">
                <X className="w-4 h-4" />
              </button>
            )}
          </div>

          {!selected ? (
            <div className="py-10 text-center text-xs text-slate-400">
              Click any appointment on the calendar to view details and take action.
            </div>
          ) : (
            <div className="space-y-4">
              <div>
                <div className="text-base font-bold text-slate-900">{selected.lead_name || 'Customer'}</div>
                <span className={`inline-block mt-1 text-[11px] font-medium px-2 py-0.5 rounded-full border ${STATUS_BADGE[selected.status]}`}>
                  {selected.status}
                </span>
              </div>

              <div className="space-y-2 text-xs text-slate-700 bg-slate-50 rounded-lg p-3 border border-slate-100">
                <div className="flex items-center gap-2">
                  <Phone className="w-3.5 h-3.5 text-slate-400" />
                  <span>{selected.lead_phone || '—'}</span>
                </div>
                <div className="flex items-center gap-2">
                  <Mail className="w-3.5 h-3.5 text-slate-400" />
                  <span className="truncate">{selected.attendee_email}</span>
                </div>
                <div className="flex items-center gap-2">
                  <Clock className="w-3.5 h-3.5 text-slate-400" />
                  <span>
                    {formatIST(selected.starts_at)} – {formatTimeShortIST(selected.ends_at)}
                  </span>
                </div>
                <div className="pt-1 border-t border-slate-200 flex justify-between">
                  <span className="text-slate-500">Service</span>
                  <span className="font-medium">{selected.service_name || 'Consultation'}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Email Status</span>
                  <span className="font-medium">{selected.email_status}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Calendar Sync</span>
                  <span className="font-medium truncate max-w-[140px]">
                    {selected.google_event_id ? 'Synced' : selected.calendar_error ? 'Failed' : 'Pending'}
                  </span>
                </div>
              </div>

              {selected.status !== 'cancelled' && (
                <div className="space-y-1.5">
                  <label className="block text-[11px] font-medium text-slate-600">Reschedule</label>
                  <input
                    type="datetime-local"
                    value={rescheduleAt}
                    onChange={(e) => setRescheduleAt(e.target.value)}
                    className="w-full px-2.5 py-1.5 border border-slate-200 rounded-lg text-xs"
                  />
                  <button
                    disabled={!rescheduleAt || busyAction}
                    onClick={() => void handleReschedule(selected.id)}
                    className="w-full py-1.5 rounded-lg bg-violet-600 hover:bg-violet-700 disabled:opacity-50 text-white text-xs font-medium"
                  >
                    Save New Time
                  </button>
                </div>
              )}

              <div className="space-y-2 pt-2 border-t border-slate-100">
                <button
                  disabled={busyAction}
                  onClick={() => void handleCallCustomer(selected)}
                  className="w-full flex items-center justify-center gap-1.5 py-2 rounded-lg border border-violet-200 bg-violet-50 hover:bg-violet-100 text-violet-700 text-xs font-medium"
                >
                  <PhoneOutgoing className="w-3.5 h-3.5" />
                  Call Customer
                </button>
                {(selected.status === 'calendar_failed' || selected.email_status === 'failed') && (
                  <button
                    disabled={busyAction}
                    onClick={() => void handleRetrySync(selected.id)}
                    className="w-full py-2 rounded-lg border border-amber-200 bg-amber-50 hover:bg-amber-100 text-amber-800 text-xs font-medium"
                  >
                    Retry Calendar / Email Sync
                  </button>
                )}
                {selected.status !== 'cancelled' && (
                  <button
                    disabled={busyAction}
                    onClick={() => void handleCancel(selected.id)}
                    className="w-full py-2 rounded-lg border border-rose-200 bg-white hover:bg-rose-50 text-rose-700 text-xs font-medium"
                  >
                    Cancel Appointment
                  </button>
                )}
                <Link
                  to={`/leads/${selected.lead_id}`}
                  className="block w-full text-center py-1.5 text-xs font-medium text-slate-600 hover:text-violet-700"
                >
                  Open Lead Profile →
                </Link>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}

function StatCard({
  label,
  value,
  icon: Icon,
  color,
}: {
  label: string;
  value: number;
  icon: typeof CalendarDays;
  color: string;
}) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 p-3.5 flex items-center justify-between">
      <div>
        <div className="text-[11px] font-medium text-slate-500">{label}</div>
        <div className="text-xl font-bold text-slate-900 mt-0.5">{value}</div>
      </div>
      <div className={`p-2 rounded-lg ${color}`}>
        <Icon className="w-4 h-4" />
      </div>
    </div>
  );
}
