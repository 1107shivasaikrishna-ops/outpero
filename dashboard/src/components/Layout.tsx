import { useState } from 'react';
import { Link, NavLink, Outlet } from 'react-router-dom';
import {
  BarChart3,
  CalendarDays,
  FlaskConical,
  Kanban,
  LogOut,
  Menu,
  MessageSquareText,
  PhoneCall,
  Plug,
  Settings,
  UserCheck,
  Users,
  X,
} from 'lucide-react';
import type { User } from '../types';

interface Props {
  user: User;
  onLogout: () => void;
}

const navItems = [
  { to: '/', label: 'Dashboard', icon: Kanban },
  { to: '/calendar', label: 'Appointments', icon: CalendarDays },
  { to: '/bookings', label: 'Bookings', icon: BarChart3 },
  { to: '/calls', label: 'Customers & Calls', icon: PhoneCall },
  { to: '/chat-test', label: 'AI Agent Tester', icon: MessageSquareText },
  { to: '/agent-lab', label: 'Agent Lab', icon: FlaskConical },
];

const secondaryItems = [
  { label: 'Leads', to: '/leads', icon: Users },
  { label: 'Integrations', to: '/integrations', icon: Plug },
  { label: 'Settings', to: '/settings', icon: Settings },
];

export function Layout({ user, onLogout }: Props) {
  const [mobileOpen, setMobileOpen] = useState(false);

  const sidebarContent = (
    <div className="flex flex-col h-full bg-white border-r border-slate-200 w-60 shrink-0">
      <div className="h-16 px-5 border-b border-slate-200 flex items-center justify-between">
        <Link
          to="/"
          onClick={() => setMobileOpen(false)}
          className="flex items-center gap-2.5 hover:opacity-85 transition"
        >
          <div className="w-8 h-8 rounded-lg bg-violet-600 text-white flex items-center justify-center font-bold text-sm">
            K
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-slate-900">Katha AI Caller</div>
            <div className="text-[11px] text-slate-400 leading-none">AI Voice &amp; Bookings</div>
          </div>
        </Link>
        <button
          onClick={() => setMobileOpen(false)}
          className="lg:hidden p-1 rounded-md text-slate-500 hover:bg-slate-100"
          aria-label="Close menu"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      <nav className="flex-1 p-3 space-y-1 overflow-y-auto">
        <div className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Workspace
        </div>
        {navItems.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            end={to === '/'}
            onClick={() => setMobileOpen(false)}
            className={({ isActive }) =>
              `flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium transition ${
                isActive
                  ? 'bg-violet-50 text-violet-700 border border-violet-100'
                  : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900 border border-transparent'
              }`
            }
          >
            <Icon className="w-4 h-4 shrink-0" />
            <span className="truncate">{label}</span>
          </NavLink>
        ))}

        <div className="px-3 pt-5 pb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Manage
        </div>
        {secondaryItems.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={label}
            to={to}
            onClick={() => setMobileOpen(false)}
            className="flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium text-slate-500 hover:bg-slate-50 hover:text-slate-900 transition"
          >
            <Icon className="w-4 h-4 shrink-0" />
            <span className="truncate">{label}</span>
          </NavLink>
        ))}
        {user.role === 'admin' && (
          <NavLink
            to="/team-approvals"
            onClick={() => setMobileOpen(false)}
            className={({ isActive }) =>
              `flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium transition ${
                isActive
                  ? 'bg-violet-50 text-violet-700 border border-violet-100'
                  : 'text-slate-500 hover:bg-slate-50 hover:text-slate-900 border border-transparent'
              }`
            }
          >
            <UserCheck className="w-4 h-4 shrink-0" />
            <span className="truncate">Team Approvals</span>
          </NavLink>
        )}
      </nav>

      <div className="p-3 border-t border-slate-200 bg-slate-50/50">
        <div className="px-2 mb-2">
          <div className="text-xs font-semibold text-slate-800 truncate">{user.full_name}</div>
          <div className="text-[11px] text-slate-500 truncate">{user.role} · {user.email}</div>
        </div>
        <button
          onClick={onLogout}
          className="w-full flex items-center justify-center gap-2 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-white hover:bg-slate-100 text-slate-700 transition"
        >
          <LogOut className="w-3.5 h-3.5" />
          Sign out
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen flex bg-slate-50">
      {/* Desktop sidebar */}
      <aside className="hidden lg:block sticky top-0 h-screen">{sidebarContent}</aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div className="relative z-10 h-full">{sidebarContent}</div>
          <div className="flex-1 bg-black/30" onClick={() => setMobileOpen(false)} />
        </div>
      )}

      <div className="flex-1 min-w-0 flex flex-col">
        <header className="lg:hidden h-14 bg-white border-b border-slate-200 px-4 flex items-center justify-between">
          <button
            onClick={() => setMobileOpen(true)}
            className="p-1.5 rounded-lg border border-slate-200 text-slate-700"
            aria-label="Open menu"
          >
            <Menu className="w-5 h-5" />
          </button>
          <Link to="/" className="text-sm font-bold text-slate-900 hover:opacity-85 transition">
            Katha AI Caller
          </Link>
          <div className="w-8" />
        </header>

        <main className="flex-1 min-w-0 p-4 sm:p-6 overflow-x-auto">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
