import { FormEvent, useEffect, useRef, useState } from 'react';
import { Mic, MicOff, PhoneOff, Send, Volume2, VolumeX } from 'lucide-react';
import { api } from '../api';

interface Msg {
  role: 'agent' | 'caller';
  text: string;
  meta?: string;
}

interface SpeechRecognitionInstance {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

export function ChatTestPage() {
  const [phone, setPhone] = useState('+919876500001');
  const [lang, setLang] = useState('en-IN');
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [ended, setEnded] = useState(false);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [voiceEnabled, setVoiceEnabled] = useState(true);
  const [listening, setListening] = useState(false);
  const [voiceNote, setVoiceNote] = useState('');
  const [showDiagnostics, setShowDiagnostics] = useState(false);
  const [telephonyInfo, setTelephonyInfo] = useState<{ provider: string; status: string; detail: string } | null>(null);
  const [outboundPhone, setOutboundPhone] = useState('');
  const [callingOutbound, setCallingOutbound] = useState(false);
  const [outboundNotice, setOutboundNotice] = useState('');
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null);
  const activeSessionRef = useRef<string | null>(null);
  const endedSessionsRef = useRef<Set<string>>(new Set());

  function stopVoiceHardware() {
    window.speechSynthesis?.cancel();
    try {
      recognitionRef.current?.stop();
    } catch {
      // Ignore if recognition already stopped
    }
    setListening(false);
  }

  function endSessionSafely(id: string | null) {
    if (!id || endedSessionsRef.current.has(id)) return;
    endedSessionsRef.current.add(id);
    void api.chatEnd(id).catch(() => undefined);
  }

  useEffect(() => {
    activeSessionRef.current = sessionId;
  }, [sessionId]);

  useEffect(() => {
    void api.providerStatus()
      .then((list) => {
        const tel = list.find((p) => p.name === 'Telephony');
        if (tel) setTelephonyInfo(tel);
      })
      .catch(() => undefined);
    return () => {
      stopVoiceHardware();
      endSessionSafely(activeSessionRef.current);
    };
  }, []);

  function speak(text: string, language: string) {
    if (!voiceEnabled || !('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = language;
    utter.rate = 1.0;
    const voices = window.speechSynthesis.getVoices();
    const match = voices.find((v) => v.lang.toLowerCase().startsWith(language.toLowerCase().split('-')[0]));
    if (match) utter.voice = match;
    window.speechSynthesis.speak(utter);
  }

  async function handleRealOutboundCall() {
    const target = outboundPhone.trim();
    if (!target) {
      setOutboundNotice('Enter a phone number to call (e.g. +919876543210).');
      return;
    }
    const confirmed = window.confirm(
      `Confirm that ${target} has given explicit consent to receive an outbound AI call from your Superfone number?`
    );
    if (!confirmed) return;
    setCallingOutbound(true);
    setOutboundNotice('');
    try {
      const call = await api.initiateOutboundCall({
        phone: target,
        consent_confirmed: confirmed,
        preferred_language: lang,
        reason: 'Outbound call initiated from AI Agent Tester',
      });
      setOutboundNotice(`Calling ${target} via ${call.provider} (status: ${call.status}). Transcript will appear in Customers & Calls.`);
    } catch (err) {
      setOutboundNotice(err instanceof Error ? err.message : 'Outbound call failed');
    } finally {
      setCallingOutbound(false);
    }
  }

  async function startSession() {
    if (sessionId && !ended) {
      endSessionSafely(sessionId);
    }
    stopVoiceHardware();
    setBusy(true);
    setVoiceNote('');
    setEnded(false);
    try {
      const res = await api.chatStart(phone, lang);
      activeSessionRef.current = res.session_id;
      setSessionId(res.session_id);
      setMessages([{ role: 'agent', text: res.reply, meta: `${res.language} · ${res.state}` }]);
      speak(res.reply, res.language);
    } finally {
      setBusy(false);
    }
  }

  async function handleEndConversation() {
    if (!sessionId || ended || busy) return;
    stopVoiceHardware();
    setBusy(true);
    setVoiceNote('');
    try {
      await api.chatEnd(sessionId);
      endedSessionsRef.current.add(sessionId);
      setEnded(true);
    } catch (err) {
      setVoiceNote(err instanceof Error ? err.message : 'Failed to end conversation');
    } finally {
      setBusy(false);
    }
  }

  async function sendText(text: string) {
    if (!sessionId || ended || !text.trim()) return;
    const clean = text.trim();
    setMessages((m) => [...m, { role: 'caller', text: clean }]);
    setBusy(true);
    try {
      const res = await api.chatMessage(sessionId, clean);
      setMessages((m) => [
        ...m,
        {
          role: 'agent',
          text: res.reply,
          meta: `${res.language} · ${res.state} · stage=${res.lead_stage} · stuck=${res.stuck_count}${res.handover_triggered ? ' · HANDOVER' : ''}`,
        },
      ]);
      speak(res.reply, res.language);
      if (res.state === 'ended' || res.state === 'handed_over') {
        setEnded(true);
        endedSessionsRef.current.add(sessionId);
        stopVoiceHardware();
      }
    } catch (err) {
      setVoiceNote(err instanceof Error ? err.message : 'Message failed');
    } finally {
      setBusy(false);
    }
  }

  async function send(e: FormEvent) {
    e.preventDefault();
    if (!input.trim() || ended) return;
    const text = input;
    setInput('');
    await sendText(text);
  }

  function toggleMic() {
    if (!sessionId || ended) return;
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
      return;
    }

    // Barge-in: stop AI speaking immediately when caller taps mic
    window.speechSynthesis?.cancel();

    const win = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionInstance;
      webkitSpeechRecognition?: new () => SpeechRecognitionInstance;
    };
    const SpeechRec = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!SpeechRec) {
      setVoiceNote('Browser speech recognition is not supported here. Use Chrome/Edge or type below.');
      return;
    }

    const rec = new SpeechRec();
    rec.lang = lang;
    rec.interimResults = false;
    rec.continuous = false;
    rec.onresult = (event) => {
      const transcript = event.results[0]?.[0]?.transcript || '';
      if (transcript.trim()) {
        void sendText(transcript);
      }
    };
    rec.onerror = (event) => {
      setVoiceNote(`Mic error: ${event.error}`);
      setListening(false);
    };
    rec.onend = () => {
      setListening(false);
    };

    recognitionRef.current = rec;
    setVoiceNote('');
    setListening(true);
    rec.start();
  }

  return (
    <div className="max-w-3xl space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Agent Tester (Voice &amp; Text)</h1>
          <p className="text-sm text-slate-500">Talk with your microphone or type in English, Telugu, or Hindi</p>
        </div>
        <button
          type="button"
          onClick={() => {
            if (voiceEnabled) window.speechSynthesis?.cancel();
            setVoiceEnabled(!voiceEnabled);
          }}
          className={`inline-flex items-center gap-2 px-3 py-2 rounded-lg border text-sm font-medium ${
            voiceEnabled ? 'bg-violet-50 border-violet-200 text-violet-700' : 'bg-white border-slate-300 text-slate-600'
          }`}
        >
          {voiceEnabled ? <Volume2 className="w-4 h-4" /> : <VolumeX className="w-4 h-4" />}
          {voiceEnabled ? 'AI Voice On' : 'AI Voice Muted'}
        </button>
      </div>

      {telephonyInfo && (
        <div className="bg-slate-50 rounded-xl border border-slate-200 px-4 py-3 text-xs text-slate-600 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <div className="font-semibold text-slate-800">
              Active Calling Line: {telephonyInfo.detail}
            </div>
            <span
              className={`px-2 py-0.5 rounded-full font-medium ${
                telephonyInfo.status === 'Configured'
                  ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                  : 'bg-amber-50 text-amber-700 border border-amber-200'
              }`}
            >
              {telephonyInfo.status}
            </span>
          </div>
          <div>
            <strong>Inbound:</strong> Dial your Superfone number to talk to the AI live.{' '}
            <strong>Outbound:</strong> Enter a number below to place a real call from your Superfone line.
          </div>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <input
              type="tel"
              value={outboundPhone}
              onChange={(e) => setOutboundPhone(e.target.value)}
              placeholder="+919876543210"
              className="px-3 py-1.5 bg-white border border-slate-300 rounded-lg text-xs text-slate-800 w-48"
            />
            <button
              type="button"
              disabled={callingOutbound}
              onClick={() => void handleRealOutboundCall()}
              className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white font-medium text-xs"
            >
              {callingOutbound ? 'Calling...' : 'Call via Superfone'}
            </button>
          </div>
          {outboundNotice && (
            <div className="text-xs font-medium text-slate-700">{outboundNotice}</div>
          )}
        </div>
      )}

      <div className="bg-white rounded-xl border border-slate-200 p-4 flex flex-wrap gap-3 items-end">
        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">Caller Phone</label>
          <input value={phone} onChange={(e) => setPhone(e.target.value)} className="px-3 py-2 border rounded-lg text-sm" />
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">Language</label>
          <select value={lang} onChange={(e) => setLang(e.target.value)} className="px-3 py-2 border rounded-lg text-sm bg-white">
            <option value="en-IN">English (en-IN)</option>
            <option value="te-IN">తెలుగు (te-IN)</option>
            <option value="hi-IN">हिन्दी (hi-IN)</option>
          </select>
        </div>
        <button
          onClick={() => void startSession()}
          disabled={busy}
          className="px-4 py-2 rounded-lg bg-violet-600 hover:bg-violet-700 text-white text-sm font-medium"
        >
          {sessionId && !ended ? 'Restart Call' : 'Start Voice Call'}
        </button>
        {sessionId && !ended && (
          <button
            type="button"
            onClick={() => void handleEndConversation()}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-700 text-sm font-medium"
          >
            <PhoneOff className="w-4 h-4" />
            End Conversation
          </button>
        )}
      </div>

      {ended && (
        <div className="p-3 rounded-lg bg-slate-100 border border-slate-300 text-slate-700 text-sm flex items-center justify-between">
          <span><strong>Conversation ended.</strong> Transcript and booking records are saved.</span>
          <button
            onClick={() => void startSession()}
            className="text-xs font-semibold text-violet-700 hover:underline"
          >
            Start New Session
          </button>
        </div>
      )}

      {voiceNote && (
        <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 text-xs">
          {voiceNote}
        </div>
      )}

      <div className="bg-white rounded-xl border border-slate-200 flex flex-col h-[58vh]">
        <div className="flex-1 p-4 space-y-3 overflow-y-auto">
          {messages.length === 0 ? (
            <p className="text-sm text-slate-400 text-center mt-16">
              Click &quot;Start Voice Call&quot; to hear the AI greet you, then click the Mic button to speak.
            </p>
          ) : (
            messages.map((m, i) => (
              <div key={i} className={`flex ${m.role === 'caller' ? 'justify-end' : 'justify-start'}`}>
                <div className={`max-w-[80%] rounded-xl px-3.5 py-2.5 text-sm ${
                  m.role === 'caller' ? 'bg-violet-600 text-white' : 'bg-slate-100 text-slate-900'
                }`}>
                  <div>{m.text}</div>
                </div>
              </div>
            ))
          )}
        </div>
        <div className="px-4 py-1.5 border-t bg-slate-50 flex items-center justify-between text-xs text-slate-500">
          <button
            type="button"
            onClick={() => setShowDiagnostics(!showDiagnostics)}
            className="hover:text-slate-700 font-medium"
          >
            {showDiagnostics ? 'Hide Developer Diagnostics' : 'Show Developer Diagnostics'}
          </button>
          {showDiagnostics && (
            <span className="font-mono text-[11px] truncate ml-3">
              {[...messages].reverse().find((m) => m.meta)?.meta ?? 'No turns yet'}
            </span>
          )}
        </div>
        <form onSubmit={send} className="p-3 border-t flex gap-2">
          <button
            type="button"
            disabled={!sessionId || ended || busy}
            onClick={toggleMic}
            title={listening ? 'Stop listening' : 'Speak into microphone'}
            className={`px-3.5 py-2 rounded-lg border text-sm font-medium inline-flex items-center gap-1.5 transition ${
              listening
                ? 'bg-red-600 border-red-600 text-white animate-pulse'
                : 'bg-slate-100 border-slate-300 text-slate-700 hover:bg-slate-200 disabled:opacity-50'
            }`}
          >
            {listening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
            {listening ? 'Listening...' : 'Speak'}
          </button>
          <input
            disabled={!sessionId || ended || busy}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={ended ? 'Conversation ended — start a new session to continue' : 'Or type caller reply (English, Telugu, or Hindi)...'}
            className="flex-1 px-3.5 py-2 border rounded-lg text-sm outline-none focus:ring-2 focus:ring-violet-500 disabled:bg-slate-50"
          />
          <button
            disabled={!sessionId || ended || busy || !input.trim()}
            className="px-4 py-2 rounded-lg bg-violet-600 disabled:opacity-50 text-white"
          >
            <Send className="w-4 h-4" />
          </button>
        </form>
      </div>
    </div>
  );
}
