import { ArrowRight, CheckCircle2, Wrench, FileSearch } from 'lucide-react';
import { CAUSE_COLORS, formatNumber, formatUSD } from '../api';

function categoryBadge(category) {
  switch (category) {
    case 'true_cash_loss':
      return <span className="badge badge-orange">True Cash Loss</span>;
    case 'missing_ledger':
      return <span className="badge badge-amber">Missing Ledger Entry</span>;
    case 'accounting_fx':
      return <span className="badge badge-grey">FX Understatement</span>;
    case 'timing_cutoff':
      return <span className="badge badge-grey">UTC Cutoff Shift</span>;
    default:
      return <span className="badge badge-green">Verified</span>;
  }
}

export default function RootCausesView({ causesData, onFilterCause }) {
  const causes = causesData?.causes || [];
  const unexplained = causesData?.unexplained;

  return (
    <>
      <div className="grid-2">
        {causes.map((c) => {
          const accent = CAUSE_COLORS[c.cause_group] || '#f97316';
          return (
            <div
              key={c.cause_group}
              className="card"
              style={{
                borderTop: `3px solid ${accent}`,
                display: 'flex',
                flexDirection: 'column',
                gap: 12,
              }}
            >
              <div className="card-header" style={{ marginBottom: 0 }}>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                    <span className="mono" style={{ fontSize: 11, color: '#71717a' }}>
                      CAUSE #{c.display_order}
                    </span>
                    {categoryBadge(c.category)}
                  </div>
                  <div className="card-title" style={{ fontSize: 17 }}>{c.title}</div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: '#fff' }}>
                    {formatUSD(c.amount_value)}
                  </div>
                  <div className="mono" style={{ fontSize: 11.5, color: '#fdba74' }}>
                    {c.share_pct}% of gap
                  </div>
                </div>
              </div>

              <div className="sub-split" style={{ marginTop: 0 }}>
                <div className="sub-box">
                  <div style={{ color: '#71717a', fontSize: 11 }}>Transactions</div>
                  <div className="mono" style={{ fontSize: 16, fontWeight: 700, marginTop: 2 }}>
                    {formatNumber(c.transactions)}
                  </div>
                </div>
                <div className="sub-box">
                  <div style={{ color: '#71717a', fontSize: 11 }}>Unique Customers</div>
                  <div className="mono" style={{ fontSize: 16, fontWeight: 700, marginTop: 2 }}>
                    {formatNumber(c.unique_customers)}
                  </div>
                </div>
              </div>

              {c.sub_breakdown && (
                <div className="sub-split" style={{ marginTop: 0 }}>
                  <div className="sub-box" style={{ borderColor: 'rgba(251, 146, 60, 0.3)' }}>
                    <div style={{ color: '#fdba74', fontSize: 11 }}>Provider Timeouts</div>
                    <div className="mono" style={{ fontWeight: 700, marginTop: 2 }}>
                      {c.sub_breakdown.timeout_transactions} tx · {formatUSD(c.sub_breakdown.timeout_value)}
                    </div>
                  </div>
                  <div className="sub-box" style={{ borderColor: 'rgba(253, 186, 116, 0.3)' }}>
                    <div style={{ color: '#fed7aa', fontSize: 11 }}>Worker Crashes</div>
                    <div className="mono" style={{ fontWeight: 700, marginTop: 2 }}>
                      {c.sub_breakdown.crash_transactions} tx · {formatUSD(c.sub_breakdown.crash_value)}
                    </div>
                  </div>
                </div>
              )}

              <p style={{ fontSize: 12.8, color: '#d4d4d8', lineHeight: 1.55 }}>
                {c.root_cause_detail}
              </p>

              <div
                style={{
                  background: '#09090b',
                  border: '1px solid #242731',
                  borderRadius: 8,
                  padding: '10px 12px',
                  fontSize: 11.8,
                  color: '#a1a1aa',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 7 }}>
                  <FileSearch size={13} style={{ marginTop: 2, flexShrink: 0, color: '#71717a' }} />
                  <span>{c.evidence_summary}</span>
                </div>
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 7 }}>
                  <Wrench size={13} style={{ marginTop: 2, flexShrink: 0, color: '#f97316' }} />
                  <span className="mono" style={{ color: '#e4e4e7' }}>Fix: {c.fix_reference}</span>
                </div>
              </div>

              <div style={{ marginTop: 'auto', paddingTop: 4 }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  style={{ width: '100%' }}
                  onClick={() => onFilterCause(c.cause_group)}
                >
                  Inspect {formatNumber(c.transactions)} Flagged Transactions <ArrowRight size={14} />
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {/* Comparison Table */}
      <div className="card">
        <div className="card-header">
          <div>
            <div className="card-title">Auditor Comparison Table</div>
            <div className="card-desc">
              Every row sums directly to the exact October 2026 discrepancy queried from SQLite
            </div>
          </div>
          {unexplained?.exact_zero && (
            <span className="chip-exact">
              <CheckCircle2 size={14} /> {formatUSD(unexplained.amount_value)} Unexplained
            </span>
          )}
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Root Cause</th>
                <th>Classification</th>
                <th className="text-right">Transactions</th>
                <th className="text-right">Unique Customers</th>
                <th className="text-right">Share</th>
                <th className="text-right">Amount (USD)</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {causes.map((c) => (
                <tr key={c.cause_group}>
                  <td style={{ fontWeight: 600 }}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                      <span
                        className="legend-swatch"
                        style={{ background: CAUSE_COLORS[c.cause_group] || '#f97316' }}
                      />
                      {c.title}
                    </span>
                  </td>
                  <td>{categoryBadge(c.category)}</td>
                  <td className="text-right mono">{formatNumber(c.transactions)}</td>
                  <td className="text-right mono">{formatNumber(c.unique_customers)}</td>
                  <td className="text-right mono" style={{ color: '#a1a1aa' }}>{c.share_pct}%</td>
                  <td className="text-right mono" style={{ fontWeight: 600 }}>
                    {formatUSD(c.amount_value)}
                  </td>
                  <td className="text-right">
                    <button
                      type="button"
                      className="btn btn-ghost"
                      onClick={() => onFilterCause(c.cause_group)}
                    >
                      View <ArrowRight size={13} />
                    </button>
                  </td>
                </tr>
              ))}
              {unexplained && (
                <tr>
                  <td style={{ fontWeight: 600, color: '#6ee7b7' }}>{unexplained.title}</td>
                  <td><span className="badge badge-green">Zero Residual</span></td>
                  <td className="text-right mono">{formatNumber(unexplained.transactions)}</td>
                  <td className="text-right mono">0</td>
                  <td className="text-right mono" style={{ color: '#6ee7b7' }}>0.00%</td>
                  <td className="text-right mono" style={{ color: '#6ee7b7', fontWeight: 600 }}>
                    {formatUSD(unexplained.amount_value)}
                  </td>
                  <td></td>
                </tr>
              )}
            </tbody>
            <tfoot>
              <tr>
                <td colSpan={2}>Total Reconciled Discrepancy</td>
                <td className="text-right mono">{formatNumber(causesData?.total_flagged_tx)}</td>
                <td className="text-right mono">—</td>
                <td className="text-right mono">100.00%</td>
                <td className="text-right mono" style={{ color: '#fdba74' }}>
                  {formatUSD(causesData?.total_discrepancy_usd)}
                </td>
                <td></td>
              </tr>
            </tfoot>
          </table>
        </div>
      </div>
    </>
  );
}
