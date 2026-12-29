import { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  AlertCircle,
  Menu,
  RefreshCw,
  Loader2,
} from 'lucide-react';
import { api, formatUSD } from './api';
import Sidebar from './components/Sidebar';
import OverviewView from './components/OverviewView';
import RootCausesView from './components/RootCausesView';
import TransactionsView from './components/TransactionsView';
import RemediationView from './components/RemediationView';

const VIEW_TITLES = {
  overview: {
    title: 'Overview',
    subtitle: 'Executive summary of the August–October 2026 refund close reconciliation',
  },
  causes: {
    title: 'Root Causes',
    subtitle: 'Evidence-backed attribution of every dollar in the discrepancy',
  },
  transactions: {
    title: 'Transactions',
    subtitle: 'Searchable SQLite audit log of all flagged refund discrepancies',
  },
  remediation: {
    title: 'Remediation & Safety',
    subtitle: 'Automated clawback block analysis and tiered customer outreach plan',
  },
};

export default function App() {
  const [activeTab, setActiveTab] = useState('overview');
  const [txCauseFilter, setTxCauseFilter] = useState('all');
  const [sidebarOpen, setSidebarOpen] = useState(false);

  const [health, setHealth] = useState(null);
  const [summary, setSummary] = useState(null);
  const [causesData, setCausesData] = useState(null);
  const [remediationData, setRemediationData] = useState(null);

  const [loading, setLoading] = useState(true);
  const [reconciling, setReconciling] = useState(false);
  const [error, setError] = useState('');
  const [toast, setToast] = useState(null);

  const showToast = useCallback((message, type = 'success') => {
    setToast({ message, type });
    setTimeout(() => {
      setToast((prev) => (prev?.message === message ? null : prev));
    }, 4500);
  }, []);

  const loadAll = useCallback(async () => {
    setError('');
    try {
      const [h, s, c, r] = await Promise.all([
        api.getHealth(),
        api.getSummary(),
        api.getCauses(),
        api.getRemediation(),
      ]);
      setHealth(h);
      setSummary(s);
      setCausesData(c);
      setRemediationData(r);
    } catch (err) {
      setError(err.message || 'Unable to connect to FastAPI backend on port 8000.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleRunReconcile = async () => {
    setReconciling(true);
    try {
      const res = await api.runReconcile();
      setSummary(res.summary);
      setCausesData(res.causes);
      const refreshedHealth = await api.getHealth();
      setHealth(refreshedHealth);
      showToast(
        `Live reconciliation #${res.summary.run_id} completed in ${res.summary.duration_ms} ms · Discrepancy ${formatUSD(
          res.summary.total_discrepancy_usd
        )} · Unexplained ${formatUSD(res.summary.unexplained_usd)}`
      );
    } catch (err) {
      showToast(`Reconciliation failed: ${err.message}`, 'error');
    } finally {
      setReconciling(false);
    }
  };

  const handleFilterCauseAndNavigate = (causeGroup) => {
    setTxCauseFilter(causeGroup);
    setActiveTab('transactions');
  };

  const viewMeta = VIEW_TITLES[activeTab] || VIEW_TITLES.overview;

  return (
    <div className="app-shell">
      <Sidebar
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        health={health}
        summary={summary}
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
      />

      <main className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="mobile-menu-btn"
              onClick={() => setSidebarOpen((v) => !v)}
              aria-label="Toggle navigation"
            >
              <Menu size={18} />
            </button>
            <div>
              <h1 className="page-title">{viewMeta.title}</h1>
              <div className="page-subtitle">{viewMeta.subtitle}</div>
            </div>
          </div>

          <div className="topbar-actions">
            {summary?.exact_match && (
              <span className="chip-exact">
                <CheckCircle2 size={14} /> Exact Match · $0.00 Unexplained
              </span>
            )}
            <button
              type="button"
              className="btn btn-secondary"
              onClick={handleRunReconcile}
              disabled={reconciling || loading}
            >
              <RefreshCw size={14} className={reconciling ? 'spinner' : ''} />
              <span>{reconciling ? 'Running…' : 'Refresh Live'}</span>
            </button>
          </div>
        </header>

        <div className="content">
          {loading ? (
            <div className="card loading-state">
              <Loader2 size={28} className="spinner" style={{ color: '#f97316', marginBottom: 12 }} />
              <div style={{ fontSize: 15, color: '#e4e4e7', fontWeight: 600 }}>
                Loading live SQLite reconciliation data…
              </div>
              <div style={{ fontSize: 12.5, marginTop: 4 }}>
                Querying FastAPI endpoints backed by <span className="mono">reconciliation.db</span>
              </div>
            </div>
          ) : error ? (
            <div className="card error-state" style={{ borderColor: 'rgba(239,68,68,0.4)' }}>
              <AlertCircle size={32} style={{ color: '#ef4444', marginBottom: 12 }} />
              <div style={{ fontSize: 16, fontWeight: 700, color: '#fff' }}>
                Backend Connection Failed
              </div>
              <p style={{ fontSize: 13, marginTop: 6, color: '#fca5a5' }}>{error}</p>
              <button
                type="button"
                className="btn btn-primary"
                style={{ marginTop: 16 }}
                onClick={() => {
                  setLoading(true);
                  loadAll();
                }}
              >
                Retry Connection
              </button>
            </div>
          ) : (
            <>
              {activeTab === 'overview' && (
                <OverviewView
                  summary={summary}
                  causesData={causesData}
                  reconciling={reconciling}
                  onRunReconcile={handleRunReconcile}
                  onNavigate={setActiveTab}
                  onFilterCause={handleFilterCauseAndNavigate}
                />
              )}
              {activeTab === 'causes' && (
                <RootCausesView
                  causesData={causesData}
                  onFilterCause={handleFilterCauseAndNavigate}
                />
              )}
              {activeTab === 'transactions' && (
                <TransactionsView
                  initialCause={txCauseFilter}
                  onCauseChange={setTxCauseFilter}
                />
              )}
              {activeTab === 'remediation' && (
                <RemediationView remediationData={remediationData} />
              )}
            </>
          )}
        </div>
      </main>

      {toast && (
        <div className={`toast ${toast.type === 'error' ? 'error' : ''}`}>
          {toast.type === 'error' ? (
            <AlertCircle size={17} style={{ color: '#ef4444', flexShrink: 0 }} />
          ) : (
            <CheckCircle2 size={17} style={{ color: '#10b981', flexShrink: 0 }} />
          )}
          <span>{toast.message}</span>
        </div>
      )}
    </div>
  );
}
