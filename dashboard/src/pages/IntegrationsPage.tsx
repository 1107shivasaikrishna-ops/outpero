import { useEffect, useState } from 'react';
import { CheckCircle2, AlertCircle, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type { CalendarStatus } from '../types';

interface ProviderInfo {
  name: string;
  provider: string;
  status: string;
  detail: string;
}

export function IntegrationsPage() {
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [calendar, setCalendar] = useState<CalendarStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  async function load() {
    setLoading(true);
    setError('');
    try {
      const [provRes, calRes] = await Promise.all([api.providerStatus(), api.calendarStatus()]);
      setProviders(provRes);
      setCalendar(calRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load integrations');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Integrations</h1>
          <p className="text-sm text-slate-500">Live status of Voice, LLM, Telephony, Calendar, and Email</p>
        </div>
        <button
          onClick={() => void load()}
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-sm font-medium"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm">{error}</div>
      )}

      {calendar && (
        <div className="bg-white rounded-xl border border-slate-200 p-4 flex items-center justify-between">
          <div>
            <div className="text-sm font-semibold text-slate-900">
              Google Calendar ({calendar.provider}) · Email ({calendar.email_provider})
            </div>
            <div className="text-xs text-slate-500 mt-0.5">
              Calendar ID: {calendar.calendar_id} · Timezone: {calendar.timezone}
            </div>
          </div>
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium ${
              calendar.configured
                ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                : 'bg-amber-50 text-amber-700 border border-amber-200'
            }`}
          >
            {calendar.configured ? <CheckCircle2 className="w-3.5 h-3.5" /> : <AlertCircle className="w-3.5 h-3.5" />}
            {calendar.configured ? 'Configured' : 'Mock / Not Configured'}
          </span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {loading && providers.length === 0 ? (
          <div className="col-span-full p-8 rounded-xl border border-slate-200 bg-white text-center text-sm text-slate-400">
            Loading provider status...
          </div>
        ) : (
          providers.map((p) => {
            const ok = p.status.toLowerCase() === 'ready' || p.status.toLowerCase() === 'connected';
            return (
              <div key={p.name} className="bg-white rounded-xl border border-slate-200 p-4 space-y-2">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="text-sm font-semibold text-slate-900">{p.name}</div>
                    <div className="text-xs text-slate-400">Provider: {p.provider}</div>
                  </div>
                  <span
                    className={`px-2.5 py-0.5 rounded-full text-xs font-medium ${
                      ok
                        ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                        : 'bg-slate-100 text-slate-700 border border-slate-200'
                    }`}
                  >
                    {p.status}
                  </span>
                </div>
                <p className="text-xs text-slate-600">{p.detail}</p>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
