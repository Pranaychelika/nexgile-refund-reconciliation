import { useEffect, useState } from 'react';
import {
  Search,
  ChevronLeft,
  ChevronRight,
  X,
  Download,
  Loader2,
} from 'lucide-react';
import {
  api,
  CAUSE_LABELS,
  TIER_LABELS,
  formatNumber,
  formatTimestamp,
  formatUSD,
} from '../api';

const CAUSE_PILLS = [
  { value: 'all', label: 'All Flagged' },
  { value: 'double_refunds', label: 'Double Refunds' },
  { value: 'blind_retries_and_crashes', label: 'Retries & Crashes' },
  { value: 'timeout_retry', label: 'Timeouts' },
  { value: 'worker_crash', label: 'Crashes' },
  { value: 'eur_fx_stale_rate', label: 'EUR FX Rate' },
  { value: 'oct_31_utc_cutoff', label: 'Oct 31 Cutoff' },
];

const PAGE_SIZE = 50;

function causeBadge(code) {
  switch (code) {
    case 'double_refund':
      return <span className="badge badge-orange">Double Refund</span>;
    case 'timeout_retry':
      return <span className="badge badge-amber">Timeout Retry</span>;
    case 'worker_crash':
      return <span className="badge badge-red">Worker Crash</span>;
    case 'utc_cutoff':
      return <span className="badge badge-grey">UTC Cutoff</span>;
    case 'fx_stale_rate':
      return <span className="badge badge-grey">Stale FX</span>;
    default:
      return <span className="badge badge-grey">{code}</span>;
  }
}

export default function TransactionsView({ initialCause = 'all', onCauseChange }) {
  const [cause, setCause] = useState(initialCause);
  const [tier, setTier] = useState('all');
  const [sort, setSort] = useState('delta_desc');
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [selectedTx, setSelectedTx] = useState(null);

  useEffect(() => {
    setCause(initialCause);
    setOffset(0);
  }, [initialCause]);

  useEffect(() => {
    const timer = setTimeout(() => {
      setSearch(searchInput.trim());
      setOffset(0);
    }, 220);
    return () => clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError('');
    api
      .getTransactions({ cause, search, tier, limit: PAGE_SIZE, offset, sort })
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [cause, search, tier, offset, sort]);

  const rows = data?.transactions || [];
  const total = data?.total_matching ?? 0;
  const startIdx = total === 0 ? 0 : offset + 1;
  const endIdx = Math.min(offset + rows.length, total);

  const exportCsv = () => {
    if (!rows.length) return;
    const headers = [
      'order_id',
      'customer_id',
      'provider_tx_id',
      'cause_code',
      'currency',
      'amount_orig',
      'settled_usd',
      'ledger_usd',
      'delta_usd',
      'settled_at_utc',
      'settlement_file',
      'status_note',
      'remediation_tier',
    ];
    const csvLines = [
      headers.join(','),
      ...rows.map((r) =>
        headers.map((h) => `"${String(r[h] ?? '').replace(/"/g, '""')}"`).join(',')
      ),
    ];
    const blob = new Blob([csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `nexgile-flagged-${cause}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <div className="card-title">Flagged Transactions Explorer</div>
          <div className="card-desc">
            {data ? (
              <>
                Showing <strong className="mono">{formatNumber(total)}</strong> matching transactions · Sum of deltas:{' '}
                <strong className="mono" style={{ color: '#fdba74' }}>
                  {formatUSD(data.total_delta_usd)}
                </strong>
              </>
            ) : (
              'Querying SQLite reconciliation.db…'
            )}
          </div>
        </div>
        <button type="button" className="btn btn-secondary" onClick={exportCsv} disabled={!rows.length}>
          <Download size={14} /> Export Page CSV
        </button>
      </div>

      {/* Cause Filter Pills */}
      <div className="pill-bar">
        {CAUSE_PILLS.map((p) => (
          <button
            key={p.value}
            type="button"
            className={`pill-btn ${cause === p.value ? 'active' : ''}`}
            onClick={() => {
              setCause(p.value);
              onCauseChange?.(p.value);
              setOffset(0);
            }}
          >
            {p.label}
          </button>
        ))}
      </div>

      {/* Search + Filters */}
      <div className="toolbar">
        <div className="search-box">
          <Search size={15} />
          <input
            type="text"
            className="input"
            placeholder="Search order ID, customer ID, provider tx, status, or CSV file…"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
          />
        </div>

        <select
          className="select"
          value={tier}
          onChange={(e) => {
            setTier(e.target.value);
            setOffset(0);
          }}
        >
          <option value="all">All Remediation Tiers</option>
          <option value="urgent_contact">Urgent ($250+)</option>
          <option value="contact">Contact ($25–$249.99)</option>
          <option value="write_off">Write-off (&lt; $25)</option>
          <option value="none">Non-Duplicate (N/A)</option>
        </select>

        <select
          className="select"
          value={sort}
          onChange={(e) => {
            setSort(e.target.value);
            setOffset(0);
          }}
        >
          <option value="delta_desc">Sort: Largest Delta</option>
          <option value="delta_asc">Sort: Smallest Delta</option>
          <option value="date_desc">Sort: Newest Settled</option>
          <option value="date_asc">Sort: Oldest Settled</option>
          <option value="customer_asc">Sort: Customer ID (A–Z)</option>
        </select>
      </div>

      {error && (
        <div className="badge badge-red" style={{ marginBottom: 12, padding: '8px 12px' }}>
          Error loading transactions: {error}
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Order ID</th>
              <th>Customer ID</th>
              <th>Cause</th>
              <th>Settled (UTC)</th>
              <th className="text-right">Settled USD</th>
              <th className="text-right">Ledger USD</th>
              <th className="text-right">Delta</th>
              <th>Status Note</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={8} style={{ textAlign: 'center', padding: 36, color: '#a1a1aa' }}>
                  <Loader2 size={18} className="spinner" style={{ verticalAlign: 'middle', marginRight: 8 }} />
                  Loading from SQLite…
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={8} style={{ textAlign: 'center', padding: 36, color: '#71717a' }}>
                  No flagged transactions match your filters.
                </td>
              </tr>
            ) : (
              rows.map((tx) => (
                <tr key={tx.id} className="clickable" onClick={() => setSelectedTx(tx)}>
                  <td className="mono" style={{ color: '#fdba74', fontWeight: 500 }}>{tx.order_id}</td>
                  <td className="mono">{tx.customer_id}</td>
                  <td>{causeBadge(tx.cause_code)}</td>
                  <td className="mono" style={{ fontSize: 11.5, color: '#a1a1aa' }}>
                    {formatTimestamp(tx.settled_at_utc)}
                  </td>
                  <td className="text-right mono">{formatUSD(tx.settled_usd)}</td>
                  <td className="text-right mono" style={{ color: '#a1a1aa' }}>
                    {formatUSD(tx.ledger_usd)}
                  </td>
                  <td className="text-right mono" style={{ fontWeight: 700, color: '#fff' }}>
                    {formatUSD(tx.delta_usd)}
                  </td>
                  <td><span className="mono" style={{ fontSize: 11, color: '#a1a1aa' }}>{tx.status_note}</span></td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      <div className="pagination">
        <span>
          Showing <strong className="mono">{formatNumber(startIdx)}–{formatNumber(endIdx)}</strong> of{' '}
          <strong className="mono">{formatNumber(total)}</strong> rows
          {cause !== 'all' ? ` (${CAUSE_LABELS[cause] || cause})` : ''}
        </span>
        <div style={{ display: 'flex', gap: 8 }}>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={offset === 0 || loading}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            <ChevronLeft size={14} /> Prev
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={offset + PAGE_SIZE >= total || loading}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Next <ChevronRight size={14} />
          </button>
        </div>
      </div>

      {/* Row Evidence Drawer */}
      {selectedTx && (
        <div className="modal-backdrop" onClick={() => setSelectedTx(null)}>
          <div className="drawer" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div>
                <div style={{ fontSize: 11, color: '#fdba74', textTransform: 'uppercase', fontWeight: 700 }}>
                  Audit Evidence Record
                </div>
                <div className="mono" style={{ fontSize: 18, fontWeight: 700, marginTop: 3 }}>
                  {selectedTx.order_id}
                </div>
              </div>
              <button type="button" className="btn btn-ghost" onClick={() => setSelectedTx(null)}>
                <X size={18} />
              </button>
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {causeBadge(selectedTx.cause_code)}
              <span className="badge badge-grey">
                Tier: {TIER_LABELS[selectedTx.remediation_tier] || selectedTx.remediation_tier}
              </span>
            </div>

            <div className="kv-grid">
              <div className="kv-key">Customer ID</div>
              <div className="mono">{selectedTx.customer_id}</div>

              <div className="kv-key">Provider TX ID</div>
              <div className="mono" style={{ fontSize: 12 }}>{selectedTx.provider_tx_id}</div>

              <div className="kv-key">Currency / Orig</div>
              <div className="mono">{selectedTx.currency} {selectedTx.amount_orig}</div>

              <div className="kv-key">Settled USD</div>
              <div className="mono">{formatUSD(selectedTx.settled_usd)}</div>

              <div className="kv-key">Ledger USD</div>
              <div className="mono">{formatUSD(selectedTx.ledger_usd)}</div>

              <div className="kv-key">Discrepancy Delta</div>
              <div className="mono" style={{ color: '#fdba74', fontWeight: 700 }}>
                {formatUSD(selectedTx.delta_usd)}
              </div>

              <div className="kv-key">Settled FX Rate</div>
              <div className="mono">{selectedTx.settled_fx_rate}</div>

              <div className="kv-key">Ledger FX Rate</div>
              <div className="mono">{selectedTx.ledger_fx_rate}</div>

              <div className="kv-key">Settled At (UTC)</div>
              <div className="mono" style={{ fontSize: 12 }}>{selectedTx.settled_at_utc}</div>

              <div className="kv-key">Ledger Closed Month</div>
              <div className="mono">{selectedTx.ledger_closed_month || 'Not Posted'}</div>

              <div className="kv-key">Settlement File</div>
              <div className="mono" style={{ fontSize: 12 }}>{selectedTx.settlement_file}</div>

              <div className="kv-key">Status Note</div>
              <div className="mono" style={{ fontSize: 12 }}>{selectedTx.status_note}</div>
            </div>

            <div className="card" style={{ padding: 14 }}>
              <div style={{ fontSize: 11, color: '#71717a', textTransform: 'uppercase', fontWeight: 700, marginBottom: 6 }}>
                Auditor Evidence Reference
              </div>
              <p style={{ fontSize: 13, color: '#e4e4e7', lineHeight: 1.55 }}>
                {selectedTx.evidence_ref}
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
