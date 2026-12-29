import {
  LayoutDashboard,
  GitBranch,
  Table2,
  ShieldAlert,
  Lock,
  Database,
} from 'lucide-react';
import { formatNumber } from '../api';

export default function Sidebar({
  activeTab,
  onSelectTab,
  health,
  summary,
  isOpen,
  onClose,
}) {
  const navItems = [
    {
      id: 'overview',
      label: 'Overview',
      icon: LayoutDashboard,
    },
    {
      id: 'causes',
      label: 'Root Causes',
      icon: GitBranch,
      badge: summary ? '4' : null,
    },
    {
      id: 'transactions',
      label: 'Transactions',
      icon: Table2,
      badge: summary ? formatNumber(summary.total_flagged_tx) : null,
    },
    {
      id: 'remediation',
      label: 'Remediation & Safety',
      icon: ShieldAlert,
      badge: 'BLOCKED',
      danger: true,
    },
  ];

  const isHealthy = health?.status === 'ok';

  return (
    <aside className={`sidebar ${isOpen ? 'open' : ''}`}>
      <div className="brand">
        <div className="brand-mark">NX</div>
        <div>
          <div className="brand-title">Nexgile</div>
          <div className="brand-sub">Refund Reconciliation</div>
        </div>
      </div>

      <div className="nav-section-label">Audit Workspace</div>
      <nav className="nav-list">
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`nav-item ${active ? 'active' : ''}`}
              onClick={() => {
                onSelectTab(item.id);
                onClose();
              }}
            >
              <span className="nav-item-left">
                <Icon size={17} />
                <span>{item.label}</span>
              </span>
              {item.badge && (
                <span className={`nav-badge ${item.danger ? 'nav-badge-danger' : ''}`}>
                  {item.badge}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="sidebar-footer">
        <div className="status-pill-card">
          <div className="status-row">
            <span className={`status-dot ${isHealthy ? '' : 'offline'}`} />
            <Database size={13} style={{ color: '#a1a1aa' }} />
            <span>{isHealthy ? 'SQLite Live' : 'API Offline'}</span>
          </div>
          <div className="status-meta">
            <div>DB: <span className="mono">{health?.database || 'reconciliation.db'}</span></div>
            <div>Python: <span className="mono">{health?.python_version || '3.12'}</span></div>
            {summary?.last_run && (
              <div>Run #{summary.last_run.id} · {summary.last_run.duration_ms} ms</div>
            )}
          </div>
        </div>

        <div className="safety-lock">
          <Lock size={14} style={{ flexShrink: 0 }} />
          <span>clawback.py blocked (read-only)</span>
        </div>
      </div>
    </aside>
  );
}
