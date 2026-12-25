import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, formatIST } from '../api';
import type { Appointment } from '../types';

export function BookingsPage() {
  const [bookings, setBookings] = useState<Appointment[]>([]);
  const [upcomingOnly, setUpcomingOnly] = useState(true);
  const [error, setError] = useState('');

  async function load(filterUpcoming: boolean) {
    setError('');
    try {
      setBookings(await api.appointments(filterUpcoming));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load bookings');
    }
  }

  useEffect(() => {
    void load(upcomingOnly);
  }, [upcomingOnly]);

  async function handleRetry(id: string) {
    setError('');
    try {
      await api.retryAppointmentSync(id);
      await load(upcomingOnly);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Retry sync failed');
    }
  }

  async function handleCancel(id: string) {
    if (!window.confirm('Cancel this booking?')) return;
    setError('');
    try {
      await api.cancelAppointment(id);
      await load(upcomingOnly);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Cancel failed');
    }
  }

  return (
    <div className="space-y-5">
      {error && (
        <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm">{error}</div>
      )}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Bookings</h1>
          <p className="text-sm text-slate-500">Calendar sync and confirmation email delivery status</p>
        </div>
        <button
          onClick={() => setUpcomingOnly(!upcomingOnly)}
          className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white text-sm font-medium"
        >
          Showing: {upcomingOnly ? 'Upcoming' : 'All'}
        </button>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
            <tr>
              <th className="text-left px-4 py-3">Date & Time (IST)</th>
              <th className="text-left px-4 py-3">Email</th>
              <th className="text-left px-4 py-3">Calendar Status</th>
              <th className="text-left px-4 py-3">Email Status</th>
              <th className="text-left px-4 py-3">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {bookings.length === 0 ? (
              <tr><td colSpan={5} className="px-4 py-8 text-center text-slate-400">No bookings yet.</td></tr>
            ) : (
              bookings.map((b) => (
                <tr key={b.id}>
                  <td className="px-4 py-3 font-medium">
                    <Link to={`/leads/${b.lead_id}`} className="hover:text-indigo-600">
                      {formatIST(b.starts_at)}
                    </Link>
                  </td>
                  <td className="px-4 py-3 text-slate-600">{b.attendee_email}</td>
                  <td className="px-4 py-3">
                    <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                      b.status === 'confirmed'
                        ? 'bg-emerald-100 text-emerald-700'
                        : b.status === 'calendar_failed'
                        ? 'bg-red-100 text-red-700'
                        : 'bg-slate-100 text-slate-700'
                    }`}>{b.status}</span>
                  </td>
                  <td className="px-4 py-3">
                    <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                      b.email_status === 'sent'
                        ? 'bg-emerald-100 text-emerald-700'
                        : b.email_status === 'failed'
                        ? 'bg-red-100 text-red-700'
                        : 'bg-amber-100 text-amber-800'
                    }`}>{b.email_status}</span>
                  </td>
                  <td className="px-4 py-3 space-x-3 text-xs font-medium">
                    {(b.status === 'calendar_failed' || b.email_status === 'failed') && (
                      <button onClick={() => void handleRetry(b.id)} className="text-indigo-600 hover:underline">
                        Retry sync
                      </button>
                    )}
                    {b.status !== 'cancelled' && (
                      <button onClick={() => void handleCancel(b.id)} className="text-red-600 hover:underline">
                        Cancel
                      </button>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
