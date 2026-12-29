import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { RefreshCw } from 'lucide-react';
import { api } from '../api';
import { type DashboardSummary, type LeadStage, ORDERED_STAGES, STAGE_LABELS } from '../types';

export function PipelinePage() {
  const [data, setData] = useState<DashboardSummary | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [refreshed, setRefreshed] = useState(false);

  async function load(manual = false) {
    setLoading(true);
    setError('');
    if (manual) setRefreshed(false);
    const minSpin = manual ? new Promise((r) => setTimeout(r, 350)) : Promise.resolve();
    try {
      const [summary] = await Promise.all([api.pipeline(), minSpin]);
      setData(summary);
      if (manual) {
        setRefreshed(true);
        setTimeout(() => setRefreshed(false), 2000);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load pipeline');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function moveStage(leadId: string, toStage: LeadStage) {
    try {
      await api.changeLeadStage(leadId, toStage, 'Moved on pipeline board');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Stage update failed');
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">CRM Pipeline</h1>
          <p className="text-sm text-slate-500">Track every inbound caller from New to Won/Lost</p>
        </div>
        <div className="flex items-center gap-3">
          {refreshed && <span className="text-xs font-medium text-emerald-600">Updated</span>}
          <button
            onClick={() => void load(true)}
            disabled={loading}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 disabled:opacity-60 text-sm font-medium"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            {loading ? 'Refreshing...' : 'Refresh'}
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm">{error}</div>
      )}

      {loading && !data && (
        <div className="p-8 rounded-xl border border-slate-200 bg-white text-center text-sm text-slate-500">
          Loading CRM pipeline...
        </div>
      )}

      {data && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
            <KpiCard label="Total Leads" value={data.total_leads} />
            <KpiCard label="Calls Today" value={data.calls_today} />
            <KpiCard label="Upcoming Bookings" value={data.upcoming_bookings} accent="indigo" />
            <KpiCard label="Missed / Failed" value={data.missed_or_failed_calls} accent="red" />
            <KpiCard label="Open Follow-ups" value={data.open_follow_ups} accent="amber" />
          </div>

          <div className="flex gap-4 overflow-x-auto pb-4">
            {data.columns.map((col) => (
              <div
                key={col.stage}
                className="w-64 shrink-0 bg-slate-100 rounded-xl p-3 flex flex-col max-h-[70vh]"
              >
                <div className="flex items-center justify-between mb-3 px-1">
                  <span className="text-sm font-semibold text-slate-800">{STAGE_LABELS[col.stage]}</span>
                  <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-white text-slate-600 border">
                    {col.count}
                  </span>
                </div>
                <div className="space-y-2.5 overflow-y-auto pr-0.5">
                  {col.leads.length === 0 ? (
                    <div className="text-xs text-slate-400 text-center py-6">No leads</div>
                  ) : (
                    col.leads.map((lead) => (
                      <div key={lead.id} className="bg-white rounded-lg p-3 shadow-sm border border-slate-200">
                        <Link
                          to={`/leads/${lead.id}`}
                          className="font-medium text-sm text-slate-900 hover:text-indigo-600 block truncate"
                        >
                          {lead.name || lead.phone_e164}
                        </Link>
                        <div className="text-xs text-slate-500 mt-0.5">{lead.phone_e164}</div>
                        {lead.requirement && (
                          <div className="text-xs text-slate-700 mt-1.5 line-clamp-2">{lead.requirement}</div>
                        )}
                        <div className="mt-2.5 flex items-center justify-between gap-2">
                          <span className="text-[11px] font-medium px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">
                            {lead.preferred_language}
                          </span>
                          <select
                            aria-label="Move stage"
                            value={lead.stage}
                            onChange={(e) => void moveStage(lead.id, e.target.value as LeadStage)}
                            className="text-xs border border-slate-200 rounded px-1.5 py-0.5 bg-white text-slate-700"
                          >
                            {ORDERED_STAGES.map((s) => (
                              <option key={s} value={s}>
                                {STAGE_LABELS[s]}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function KpiCard({
  label,
  value,
  accent,
}: {
  label: string;
  value: number;
  accent?: 'indigo' | 'red' | 'amber';
}) {
  const color =
    accent === 'indigo'
      ? 'text-indigo-600'
      : accent === 'red'
      ? 'text-red-600'
      : accent === 'amber'
      ? 'text-amber-600'
      : 'text-slate-900';
  return (
    <div className="bg-white rounded-xl p-4 border border-slate-200 shadow-sm">
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className={`text-2xl font-bold mt-1 ${color}`}>{value}</div>
    </div>
  );
}
