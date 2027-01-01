import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, formatIST } from '../api';
import type { Call, CallDetail } from '../types';

export function CallsPage() {
  const [calls, setCalls] = useState<Call[]>([]);
  const [missedOnly, setMissedOnly] = useState(false);
  const [selected, setSelected] = useState<CallDetail | null>(null);
  const [error, setError] = useState('');

  async function load(filterMissed: boolean) {
    setError('');
    try {
      setCalls(await api.calls(filterMissed));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load calls');
    }
  }

  useEffect(() => {
    void load(missedOnly);
    const id = window.setInterval(() => {
      void load(missedOnly);
    }, 5000);
    return () => window.clearInterval(id);
  }, [missedOnly]);

  async function openCall(id: string) {
    setError('');
    try {
      setSelected(await api.callDetail(id));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load call transcript');
    }
  }

  async function setCallStatus(id: string, status: Call['status']) {
    setError('');
    try {
      await api.updateCallStatus(id, status);
      await load(missedOnly);
      setSelected(await api.callDetail(id));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update call status');
    }
  }

  return (
    <div className="space-y-5">
      {error && (
        <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm">{error}</div>
      )}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Call History</h1>
          <p className="text-sm text-slate-500">Review transcripts, turn latency, costs, and missed/failed calls</p>
        </div>
        <div className="flex rounded-lg border border-slate-300 bg-white overflow-hidden text-sm">
          <button
            onClick={() => setMissedOnly(false)}
            className={`px-3.5 py-2 ${!missedOnly ? 'bg-indigo-600 text-white' : 'text-slate-700'}`}
          >
            All Calls
          </button>
          <button
            onClick={() => setMissedOnly(true)}
            className={`px-3.5 py-2 ${missedOnly ? 'bg-red-600 text-white' : 'text-slate-700'}`}
          >
            Missed / Failed
          </button>
        </div>
      </div>

      <div className="grid lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
              <tr>
                <th className="text-left px-4 py-3">Caller / Target</th>
                <th className="text-left px-4 py-3">Direction</th>
                <th className="text-left px-4 py-3">Status</th>
                <th className="text-left px-4 py-3">Lang</th>
                <th className="text-left px-4 py-3">Duration</th>
                <th className="text-left px-4 py-3">Est. Cost</th>
                <th className="text-left px-4 py-3">Time (IST)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {calls.length === 0 ? (
                <tr><td colSpan={7} className="px-4 py-8 text-center text-slate-400">No calls found.</td></tr>
              ) : (
                calls.map((c) => (
                  <tr
                    key={c.id}
                    onClick={() => void openCall(c.id)}
                    className={`cursor-pointer hover:bg-slate-50 ${selected?.id === c.id ? 'bg-indigo-50/50' : ''}`}
                  >
                    <td className="px-4 py-3 font-medium">
                      {c.lead_id ? (
                        <Link to={`/leads/${c.lead_id}`} className="hover:text-indigo-600" onClick={(e) => e.stopPropagation()}>
                          {c.direction === 'outbound' ? c.to_phone : c.from_phone}
                        </Link>
                      ) : (c.direction === 'outbound' ? c.to_phone : c.from_phone)}
                    </td>
                    <td className="px-4 py-3">
                      <span className={`text-xs px-2 py-0.5 rounded font-medium ${
                        c.direction === 'outbound' ? 'bg-indigo-100 text-indigo-700' : 'bg-slate-100 text-slate-700'
                      }`}>
                        {c.direction}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                        c.status === 'missed' || c.status === 'failed'
                          ? 'bg-red-100 text-red-700'
                          : c.status === 'transferred'
                          ? 'bg-amber-100 text-amber-800'
                          : 'bg-emerald-100 text-emerald-700'
                      }`}>
                        {c.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-slate-600">{c.language_detected || '—'}</td>
                    <td className="px-4 py-3 text-slate-600">{c.duration_seconds ? `${c.duration_seconds}s` : '—'}</td>
                    <td className="px-4 py-3 text-slate-600">{c.estimated_cost_inr != null ? `₹${Number(c.estimated_cost_inr).toFixed(2)}` : '—'}</td>
                    <td className="px-4 py-3 text-xs text-slate-500">{formatIST(c.started_at)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-5 h-fit max-h-[75vh] overflow-y-auto">
          <h2 className="font-semibold text-slate-900 mb-3">Transcript & Summary</h2>
          {!selected ? (
            <p className="text-sm text-slate-400">Select a call to inspect its transcript.</p>
          ) : (
            <div className="space-y-3">
              {selected.status === 'in_progress' && (
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => void setCallStatus(selected.id, 'completed')}
                    className="px-2.5 py-1 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-medium"
                  >
                    Mark Completed
                  </button>
                  <button
                    type="button"
                    onClick={() => void setCallStatus(selected.id, 'failed')}
                    className="px-2.5 py-1 rounded-md bg-red-600 hover:bg-red-700 text-white text-xs font-medium"
                  >
                    Mark Failed
                  </button>
                </div>
              )}
              {selected.summary && (
                <div className="p-3 rounded-lg bg-slate-50 text-xs text-slate-700 border">{selected.summary}</div>
              )}
              {selected.error_message && (
                <div className="p-3 rounded-lg bg-red-50 text-xs text-red-700 border border-red-200">{selected.error_message}</div>
              )}
              <div className="space-y-2">
                {selected.transcripts.map((t) => (
                  <div
                    key={t.id}
                    className={`p-2.5 rounded-lg text-sm ${
                      t.speaker === 'agent'
                        ? 'bg-indigo-50 text-slate-900'
                        : 'bg-slate-100 text-slate-900'
                    }`}
                  >
                    <div className="text-[11px] font-medium text-slate-500 flex justify-between mb-0.5">
                      <span className="uppercase">{t.speaker}</span>
                      <span>{t.latency_ms != null ? `${t.latency_ms} ms` : ''}</span>
                    </div>
                    {t.text}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
