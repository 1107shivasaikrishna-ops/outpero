import { FormEvent, useEffect, useState } from 'react';
import { CalendarCheck, CheckCircle2 } from 'lucide-react';
import { api } from '../api';
import type { Service, SlotOption } from '../types';

export function PublicBookingPage() {
  const [services, setServices] = useState<Service[]>([]);
  const [serviceId, setServiceId] = useState('');
  const [preferredDate, setPreferredDate] = useState(() =>
    new Date(Date.now() + 86400000).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
  );
  const [slots, setSlots] = useState<SlotOption[]>([]);
  const [selectedSlot, setSelectedSlot] = useState<SlotOption | null>(null);
  const [attemptId, setAttemptId] = useState(() => crypto.randomUUID());
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [email, setEmail] = useState('');
  const [language, setLanguage] = useState('en-IN');
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmation, setConfirmation] = useState<string | null>(null);

  useEffect(() => {
    void api.publicServices().then((list) => {
      setServices(list);
      if (list[0]) setServiceId(list[0].id);
    }).catch(() => setError('Unable to load services right now.'));
  }, []);

  useEffect(() => {
    if (!preferredDate) return;
    setSelectedSlot(null);
    setError('');
    void api.publicAvailability(preferredDate, serviceId || undefined, 16)
      .then(setSlots)
      .catch((err) => setError(err instanceof Error ? err.message : 'Could not load available slots'));
  }, [preferredDate, serviceId]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedSlot) {
      setError('Please select an available time slot.');
      return;
    }
    if (!consent) {
      setError('Please confirm consent before booking.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const res = await api.publicBook({
        name,
        phone,
        email,
        service_id: serviceId || undefined,
        starts_at: selectedSlot.starts_at,
        ends_at: selectedSlot.ends_at,
        preferred_language: language,
        consent_confirmed: consent,
        booking_attempt_id: attemptId,
      });
      setConfirmation(res.message);
      setSelectedSlot(null);
      setConsent(false);
      setAttemptId(crypto.randomUUID()); // New UUID only after booking succeeds
      setSlots((prev) => prev.filter((s) => s.starts_at !== selectedSlot.starts_at));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Booking failed');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 py-10 px-4">
      <div className="max-w-2xl mx-auto bg-white rounded-2xl border border-slate-200 shadow-sm p-8 space-y-6">
        <div className="flex items-center gap-3">
          <div className="p-2.5 rounded-xl bg-indigo-600 text-white">
            <CalendarCheck className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-2xl font-bold text-slate-900">Book an Appointment</h1>
            <p className="text-sm text-slate-500">Pick a service and an open time slot (IST / Asia/Kolkata)</p>
          </div>
        </div>

        {confirmation && (
          <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm flex items-start gap-2.5">
            <CheckCircle2 className="w-5 h-5 shrink-0 mt-0.5" />
            <div>{confirmation}</div>
          </div>
        )}
        {error && (
          <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 text-sm">{error}</div>
        )}

        <form onSubmit={handleSubmit} className="space-y-5">
          <div className="grid sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Service</label>
              <select
                value={serviceId}
                onChange={(e) => setServiceId(e.target.value)}
                className="w-full px-3 py-2 border rounded-lg text-sm bg-white"
              >
                {services.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({s.duration_minutes} min)
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Date</label>
              <input
                type="date"
                value={preferredDate}
                onChange={(e) => setPreferredDate(e.target.value)}
                className="w-full px-3 py-2 border rounded-lg text-sm"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-600 mb-2">Available Time Slots</label>
            {slots.length === 0 ? (
              <p className="text-sm text-slate-400">No open slots for this date. Try another day.</p>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {slots.map((slot) => (
                  <button
                    type="button"
                    key={slot.starts_at}
                    onClick={() => setSelectedSlot(slot)}
                    className={`px-3 py-2 rounded-lg border text-xs font-medium transition ${
                      selectedSlot?.starts_at === slot.starts_at
                        ? 'bg-indigo-600 border-indigo-600 text-white'
                        : 'bg-white border-slate-300 text-slate-700 hover:bg-slate-50'
                    }`}
                  >
                    {slot.label_local}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="grid sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Full Name</label>
              <input required value={name} onChange={(e) => setName(e.target.value)} className="w-full px-3 py-2 border rounded-lg text-sm" />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Phone Number</label>
              <input required value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+919876543210" className="w-full px-3 py-2 border rounded-lg text-sm" />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Email Address</label>
              <input required type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" className="w-full px-3 py-2 border rounded-lg text-sm" />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-600 mb-1">Preferred Language</label>
              <select value={language} onChange={(e) => setLanguage(e.target.value)} className="w-full px-3 py-2 border rounded-lg text-sm bg-white">
                <option value="en-IN">English</option>
                <option value="te-IN">తెలుగు</option>
                <option value="hi-IN">हिन्दी</option>
              </select>
            </div>
          </div>

          <label className="flex items-start gap-2.5 text-xs text-slate-600 cursor-pointer">
            <input
              type="checkbox"
              checked={consent}
              onChange={(e) => setConsent(e.target.checked)}
              className="mt-0.5 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            />
            <span>
              I consent to my contact details being used to schedule this appointment and receive booking confirmation.
            </span>
          </label>

          <button
            type="submit"
            disabled={busy || !selectedSlot || !consent}
            className="w-full py-2.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white font-medium text-sm"
          >
            {busy ? 'Booking...' : 'Confirm Appointment'}
          </button>
        </form>
      </div>
    </div>
  );
}
