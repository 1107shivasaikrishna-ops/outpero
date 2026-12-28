import { useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { api, getToken } from './api';
import { Layout } from './components/Layout';
import { AgentLabPage } from './pages/AgentLabPage';
import { BookingsPage } from './pages/BookingsPage';
import { CalendarPage } from './pages/CalendarPage';
import { CallsPage } from './pages/CallsPage';
import { ChatTestPage } from './pages/ChatTestPage';
import { IntegrationsPage } from './pages/IntegrationsPage';
import { LeadDetailPage } from './pages/LeadDetailPage';
import { LeadsPage } from './pages/LeadsPage';
import { LoginPage } from './pages/LoginPage';
import { PipelinePage } from './pages/PipelinePage';
import { PublicBookingPage } from './pages/PublicBookingPage';
import { SettingsPage } from './pages/SettingsPage';
import { SignupPage } from './pages/SignupPage';
import { TeamApprovalsPage } from './pages/TeamApprovalsPage';
import type { User } from './types';

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(true);

  useEffect(() => {
    async function restore() {
      if (!getToken()) {
        setChecking(false);
        return;
      }
      try {
        setUser(await api.me());
      } catch {
        setUser(null);
      } finally {
        setChecking(false);
      }
    }
    void restore();

    const onUnauthorized = () => setUser(null);
    window.addEventListener('auth:unauthorized', onUnauthorized);
    return () => window.removeEventListener('auth:unauthorized', onUnauthorized);
  }, []);

  if (checking) {
    return <div className="min-h-screen flex items-center justify-center text-slate-500 text-sm">Loading...</div>;
  }

  if (!user) {
    return (
      <BrowserRouter>
        <Routes>
          <Route path="/book" element={<PublicBookingPage />} />
          <Route path="/signup" element={<SignupPage />} />
          <Route path="*" element={<LoginPage onLogin={setUser} />} />
        </Routes>
      </BrowserRouter>
    );
  }

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/book" element={<PublicBookingPage />} />
        <Route
          element={
            <Layout
              user={user}
              onLogout={() => {
                void api.logout().then(() => setUser(null));
              }}
            />
          }
        >
          <Route index element={<PipelinePage />} />
          <Route path="calendar" element={<CalendarPage />} />
          <Route path="leads" element={<LeadsPage />} />
          <Route path="leads/:id" element={<LeadDetailPage user={user} />} />
          <Route path="integrations" element={<IntegrationsPage />} />
          <Route path="settings" element={<SettingsPage user={user} />} />
          <Route
            path="team-approvals"
            element={user.role === 'admin' ? <TeamApprovalsPage /> : <Navigate to="/" replace />}
          />
          <Route path="bookings" element={<BookingsPage />} />
          <Route path="calls" element={<CallsPage />} />
          <Route path="chat-test" element={<ChatTestPage />} />
          <Route path="agent-lab" element={<AgentLabPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
