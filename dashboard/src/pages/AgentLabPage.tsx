import { useEffect, useState } from 'react';
import { CheckCircle2, FlaskConical, Play, RefreshCw, XCircle } from 'lucide-react';
import { api } from '../api';

interface ProviderItem {
  name: string;
  provider: string;
  status: string;
  detail: string;
}

interface ScenarioItem {
  id: string;
  category: string;
  name: string;
  description: string;
}

interface RunResult {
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
}

export function AgentLabPage() {
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [scenarios, setScenarios] = useState<ScenarioItem[]>([]);
  const [results, setResults] = useState<RunResult[]>([]);
  const [selectedResult, setSelectedResult] = useState<RunResult | null>(null);
  const [category, setCategory] = useState('All');
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');

  async function loadInitial() {
    setError('');
    try {
      const [p, s] = await Promise.all([api.providerStatus(), api.labScenarios()]);
      setProviders(p);
      setScenarios(s);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load Agent Lab');
    }
  }

  useEffect(() => {
    void loadInitial();
  }, []);

  async function run(scenarioId?: string) {
    setRunning(true);
    setError('');
    try {
      const res = await api.runLabScenarios(scenarioId);
      if (scenarioId) {
        setResults((prev) => {
          const rest = prev.filter((r) => r.id !== scenarioId);
          return [...res, ...rest];
        });
      } else {
        setResults(res);
      }
      if (res[0]) setSelectedResult(res[0]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Scenario execution failed');
    } finally {
      setRunning(false);
    }
  }

  const categories = ['All', ...Array.from(new Set(scenarios.map((s) => s.category)))];
  const visibleScenarios = scenarios.filter((s) => category === 'All' || s.category === category);
  const resultMap = new Map(results.map((r) => [r.id, r]));
  const passedCount = results.filter((r) => r.passed).length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900 flex items-center gap-2">
            <FlaskConical className="w-5 h-5 text-violet-600" />
            AI Agent Testing Lab
          </h1>
          <p className="text-xs text-slate-500">
            Executes real backend services in isolated in-memory test DBs (never touches customer records or paid APIs)
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => void loadInitial()}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs font-medium hover:bg-slate-50"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          <button
            disabled={running}
            onClick={() => void run()}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-violet-600 hover:bg-violet-700 disabled:opacity-60 text-white text-xs font-medium"
          >
            <Play className="w-3.5 h-3.5" />
            {running ? 'Running...' : 'Run All Scenarios'}
          </button>
        </div>
      </div>

      {error && <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs">{error}</div>}

      {/* Provider Status Cards */}
      <section className="space-y-2">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">Provider Status</h2>
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
          {providers.map((p) => (
            <div key={p.name} className="bg-white rounded-xl border border-slate-200 p-3">
              <div className="flex items-center justify-between gap-1">
                <span className="text-xs font-semibold text-slate-800">{p.name}</span>
                <span
                  className={`text-[10px] font-semibold px-1.5 py-0.5 rounded-full ${
                    p.status === 'Configured'
                      ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                      : p.status === 'Mock'
                      ? 'bg-violet-50 text-violet-700 border border-violet-200'
                      : 'bg-amber-50 text-amber-700 border border-amber-200'
                  }`}
                >
                  {p.status}
                </span>
              </div>
              <div className="text-[11px] text-slate-500 mt-1 truncate">{p.provider}</div>
              <div className="text-[10px] text-slate-400 mt-0.5 truncate">{p.detail}</div>
            </div>
          ))}
        </div>
      </section>

      {results.length > 0 && (
        <div className="p-3 rounded-xl bg-white border border-slate-200 flex items-center justify-between text-xs">
          <span>
            Last run summary: <strong className="text-emerald-700">{passedCount} passed</strong> /{' '}
            <strong className={results.length - passedCount > 0 ? 'text-rose-700' : 'text-slate-600'}>
              {results.length - passedCount} failed
            </strong>
          </span>
          <span className="text-slate-400">Total scenarios executed: {results.length}</span>
        </div>
      )}

      {/* Scenario Runner + Transcript Inspector */}
      <div className="grid lg:grid-cols-3 gap-4 items-start">
        <div className="lg:col-span-2 bg-white rounded-xl border border-slate-200 overflow-hidden">
          <div className="p-3 border-b border-slate-200 flex flex-wrap gap-1.5">
            {categories.map((c) => (
              <button
                key={c}
                onClick={() => setCategory(c)}
                className={`px-2.5 py-1 rounded-lg text-xs font-medium ${
                  category === c ? 'bg-violet-600 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                }`}
              >
                {c}
              </button>
            ))}
          </div>
          <div className="divide-y divide-slate-100">
            {visibleScenarios.map((scn) => {
              const res = resultMap.get(scn.id);
              return (
                <div
                  key={scn.id}
                  onClick={() => res && setSelectedResult(res)}
                  className={`p-3.5 flex items-center justify-between gap-3 ${res ? 'cursor-pointer hover:bg-slate-50' : ''}`}
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">
                        {scn.category}
                      </span>
                      <span className="text-sm font-medium text-slate-900 truncate">{scn.name}</span>
                    </div>
                    <p className="text-xs text-slate-500 mt-0.5">{scn.description}</p>
                    {res?.error && <p className="text-xs text-rose-600 mt-1">{res.error}</p>}
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {res && (
                      <span
                        className={`inline-flex items-center gap-1 text-xs font-semibold px-2 py-0.5 rounded-full ${
                          res.passed ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
                        }`}
                      >
                        {res.passed ? <CheckCircle2 className="w-3.5 h-3.5" /> : <XCircle className="w-3.5 h-3.5" />}
                        {res.passed ? `PASS (${res.duration_ms}ms)` : 'FAIL'}
                      </span>
                    )}
                    <button
                      disabled={running}
                      onClick={(e) => {
                        e.stopPropagation();
                        void run(scn.id);
                      }}
                      className="px-2.5 py-1 rounded-lg border border-slate-200 hover:bg-slate-100 text-xs font-medium"
                    >
                      Run
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <aside className="bg-white rounded-xl border border-slate-200 p-4 space-y-3">
          <h2 className="text-sm font-semibold text-slate-900 border-b border-slate-100 pb-2">Execution Details</h2>
          {!selectedResult ? (
            <p className="text-xs text-slate-400 py-8 text-center">Run a scenario to inspect its transcript and CRM state.</p>
          ) : (
            <div className="space-y-3 text-xs">
              <div className="font-semibold text-slate-800">{selectedResult.name}</div>
              <div className="grid grid-cols-2 gap-2 bg-slate-50 p-2.5 rounded-lg border border-slate-100">
                <div>State: <strong>{selectedResult.final_state}</strong></div>
                <div>Stage: <strong>{selectedResult.lead_stage}</strong></div>
                <div>Appt: <strong>{selectedResult.appointment_status || '—'}</strong></div>
                <div>Email: <strong>{selectedResult.email_status || '—'}</strong></div>
              </div>
              {selectedResult.transcript.length > 0 && (
                <div className="space-y-1.5 max-h-80 overflow-y-auto">
                  {selectedResult.transcript.map((t, i) => (
                    <div
                      key={i}
                      className={`p-2 rounded-lg ${
                        t.role === 'user' ? 'bg-violet-600 text-white ml-4' : 'bg-slate-100 text-slate-800 mr-4'
                      }`}
                    >
                      <div className="text-[10px] opacity-70 uppercase mb-0.5">{t.role}</div>
                      {t.content}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
