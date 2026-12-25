import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, PhoneOutgoing, ShieldAlert } from 'lucide-react';
import { api, formatIST } from '../api';
import { type LeadDetail, type LeadStage, ORDERED_STAGES, STAGE_LABELS, type User } from '../types';

export function LeadDetailPage({ user }: { user: User }) {
  const { id } = useParams<{ id: string }>();
  const [lead, setLead] = useState<LeadDetail | null>(null);
  const [error, setError] = useState('');
  const [callNotice, setCallNotice] = useState('');
  const [calling, setCalling] = useState(false);

  async function load() {
    if (!id) return;
    setError('');
    try {
      setLead(await api.leadDetail(id));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load lead');
    }
  }

  useEffect(() => {
    void load();
  }, [id]);

  async function handleStage(stage: LeadStage) {
    if (!lead) return;
    try {
      await api.changeLeadStage(lead.id, stage, 'Updated from Lead Detail');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update stage');
    }
  }

  async function handleRetrySync(apptId: string) {
    try {
      await api.retryAppointmentSync(apptId);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Retry sync failed');
    }
  }

  async function handleResolveFollowUp(fupId: string) {
    try {
      await api.updateFollowUp(fupId, 'done');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update follow-up');
    }
  }

  async function handleErase() {
    if (!lead) return;
    if (!window.confirm('Erase all personal data for this lead (DPDP Act)? This cannot be undone.')) {
      return;
    }
    try {
      await api.eraseLead(lead.id);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to erase lead');
    }
  }

  async function handleOutboundCall() {
    if (!lead) return;
    setError('');
    setCallNotice('');
    let consentConfirmed = lead.consent_recorded;
    if (!consentConfirmed) {
      consentConfirmed = window.confirm(
        'Customer consent is not yet recorded. Confirm that this customer has consented to receive an automated AI call?'
      );
      if (!consentConfirmed) return;
    }
    setCalling(true);
    try {
      const call = await api.initiateOutboundCall({
        lead_id: lead.id,
        consent_confirmed: consentConfirmed,
        reason: 'Staff-initiated outbound follow-up',
      });
      setCallNotice(`Outbound call initiated (${call.provider}: ${call.status}).`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Outbound call failed');
    } finally {
      setCalling(false);
    }
  }

  if (error) return <div className="p-4 bg-red-50 text-red-700 rounded-lg text-sm">{error}</div>;
  if (!lead) return <div className="text-sm text-slate-500">Loading lead...</div>;

  return (
    <div className="space-y-6 max-w-5xl">
      <Link to="/" className="inline-flex items-center gap-1.5 text-sm text-slate-600 hover:text-indigo-600">
        <ArrowLeft className="w-4 h-4" /> Back to Pipeline
      </Link>

      {callNotice && (
        <div className="p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm">
          {callNotice}
        </div>
      )}

      <div className="bg-white rounded-xl border border-slate-200 p-6 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">{lead.name || 'Unnamed Caller'}</h1>
          <div className="text-sm text-slate-600 mt-1 space-x-3">
            <span>{lead.phone_e164}</span>
            <span>{lead.email || 'No email'}</span>
            <span className="px-2 py-0.5 rounded bg-slate-100 text-xs">{lead.preferred_language}</span>
          </div>
          {lead.requirement && (
            <p className="text-sm text-slate-700 mt-2">
              <strong>Requirement:</strong> {lead.requirement}
            </p>
          )}
          <div className="text-xs text-slate-500 mt-2">
            DPDP disclosure recorded: <strong>{lead.consent_recorded ? 'Yes' : 'No'}</strong>
          </div>
        </div>
        <div className="flex flex-col items-end gap-2">
          <div className="flex items-center gap-2">
            {!lead.erased_at && (
              <button
                onClick={() => void handleOutboundCall()}
                disabled={calling}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white text-sm font-medium"
              >
                <PhoneOutgoing className="w-4 h-4" />
                {calling ? 'Calling...' : 'Call Lead'}
              </button>
            )}
            <select
              value={lead.stage}
              onChange={(e) => void handleStage(e.target.value as LeadStage)}
              className="px-3 py-2 rounded-lg border border-slate-300 bg-white text-sm font-medium"
            >
              {ORDERED_STAGES.map((s) => (
                <option key={s} value={s}>{STAGE_LABELS[s]}</option>
              ))}
            </select>
          </div>
          {user.role === 'admin' && !lead.erased_at && (
            <button
              onClick={() => void handleErase()}
              className="inline-flex items-center gap-1.5 text-xs text-red-600 hover:text-red-700"
            >
              <ShieldAlert className="w-3.5 h-3.5" /> Erase PII (DPDP)
            </button>
          )}
        </div>
      </div>

      <div className="grid md:grid-cols-2 gap-6">
        <section className="bg-white rounded-xl border border-slate-200 p-5">
          <h2 className="font-semibold text-slate-900 mb-3">Appointments</h2>
          {lead.appointments.length === 0 ? (
            <p className="text-sm text-slate-400">No appointments yet.</p>
          ) : (
            <div className="space-y-3">
              {lead.appointments.map((a) => (
                <div key={a.id} className="p-3 rounded-lg bg-slate-50 border border-slate-200 text-sm">
                  <div className="font-medium">{formatIST(a.starts_at)}</div>
                  <div className="text-xs text-slate-600 mt-0.5">{a.attendee_email}</div>
                  <div className="flex items-center gap-2 mt-2">
                    <span className="text-xs px-2 py-0.5 rounded bg-indigo-50 text-indigo-700">{a.status}</span>
                    <span className="text-xs px-2 py-0.5 rounded bg-slate-200 text-slate-700">
                      email: {a.email_status}
                    </span>
                    {(a.status === 'calendar_failed' || a.email_status === 'failed') && (
                      <button
                        onClick={() => void handleRetrySync(a.id)}
                        className="text-xs font-medium text-indigo-600 hover:underline ml-auto"
                      >
                        Retry sync
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="bg-white rounded-xl border border-slate-200 p-5">
          <h2 className="font-semibold text-slate-900 mb-3">Follow-ups</h2>
          {lead.follow_ups.length === 0 ? (
            <p className="text-sm text-slate-400">No follow-up tasks.</p>
          ) : (
            <div className="space-y-3">
              {lead.follow_ups.map((f) => (
                <div key={f.id} className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-sm">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-amber-900">{f.reason}</span>
                    <span className="text-xs text-amber-800">{f.status}</span>
                  </div>
                  {f.notes && <div className="text-xs text-amber-900 mt-1">{f.notes}</div>}
                  {f.status !== 'done' && (
                    <button
                      onClick={() => void handleResolveFollowUp(f.id)}
                      className="text-xs font-medium text-indigo-700 hover:underline mt-2"
                    >
                      Mark done
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      <section className="bg-white rounded-xl border border-slate-200 p-5">
        <h2 className="font-semibold text-slate-900 mb-3">Stage History</h2>
        <div className="space-y-2 text-sm">
          {lead.stage_history.map((h) => (
            <div key={h.id} className="flex items-center justify-between border-b border-slate-100 pb-2">
              <div>
                <span className="font-medium">{h.from_stage ? STAGE_LABELS[h.from_stage] : '—'}</span>
                {' → '}
                <span className="font-medium text-indigo-600">{STAGE_LABELS[h.to_stage]}</span>
                {h.reason && <span className="text-slate-500 ml-2">({h.reason})</span>}
              </div>
              <div className="text-xs text-slate-400">{h.changed_by_type} · {formatIST(h.created_at)}</div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
