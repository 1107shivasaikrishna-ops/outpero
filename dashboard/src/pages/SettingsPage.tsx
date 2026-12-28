import { useEffect, useState } from 'react';
import { ExternalLink, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type { Service, User } from '../types';

interface Props {
  user: User;
}

export function SettingsPage({ user }: Props) {
  const [services, setServices] = useState<Service[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  async function load() {
    setLoading(true);
    setError('');
    try {
      setServices(await api.services());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load settings');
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
          <h1 className="text-2xl font-bold text-slate-900">Settings</h1>
          <p className="text-sm text-slate-500">Account, public booking link, and configured services</p>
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

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-2">
          <h2 className="text-sm font-semibold text-slate-900">Signed-in User</h2>
          <div className="text-sm text-slate-700">{user.full_name}</div>
          <div className="text-xs text-slate-500">
            {user.email} · Role: <span className="font-medium uppercase">{user.role}</span>
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 space-y-2">
          <h2 className="text-sm font-semibold text-slate-900">Customer Self-Booking Page</h2>
          <p className="text-xs text-slate-500">Share this public URL with customers for direct slot booking.</p>
          <a
            href="/book"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-violet-700 hover:underline"
          >
            Open /book <ExternalLink className="w-3.5 h-3.5" />
          </a>
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-200">
          <h2 className="text-sm font-semibold text-slate-900">Configured Services</h2>
        </div>
        <div className="divide-y divide-slate-100">
          {loading && services.length === 0 ? (
            <div className="p-6 text-center text-sm text-slate-400">Loading services...</div>
          ) : services.length === 0 ? (
            <div className="p-6 text-center text-sm text-slate-400">No services configured</div>
          ) : (
            services.map((s) => (
              <div key={s.id} className="px-4 py-3 flex items-center justify-between text-sm">
                <div>
                  <div className="font-medium text-slate-900">{s.name}</div>
                  {s.description && <div className="text-xs text-slate-500">{s.description}</div>}
                </div>
                <div className="text-right text-xs text-slate-600">
                  <div>{s.duration_minutes} mins</div>
                  <div className="font-medium text-slate-800">
                    {s.price_inr !== null ? `₹${s.price_inr}` : 'Price on consultation'}
                  </div>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
