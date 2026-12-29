import {
  Landmark,
  BookOpenCheck,
  AlertTriangle,
  CheckCircle2,
  RefreshCw,
  ArrowRight,
  Clock,
  ShieldAlert,
} from 'lucide-react';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Cell,
  PieChart,
  Pie,
} from 'recharts';
import { CAUSE_COLORS, formatNumber, formatTimestamp, formatUSD } from '../api';

function CustomTooltip({ active, payload }) {
  if (!active || !payload?.length) return null;
  const item = payload[0].payload;
  return (
    <div className="chart-tooltip">
      <div className="chart-tooltip-title">{item.title}</div>
      <div className="mono" style={{ color: '#fdba74', fontWeight: 600 }}>
        {formatUSD(item.amount_value)}
      </div>
      <div style={{ color: '#a1a1aa', marginTop: 3 }}>
        {formatNumber(item.transactions)} tx · {item.share_pct}% of gap
      </div>
    </div>
  );
}

export default function OverviewView({
  summary,
  causesData,
  reconciling,
  onRunReconcile,
  onNavigate,
  onFilterCause,
}) {
  const causes = causesData?.causes || [];
  const totalGap = Number(summary?.total_discrepancy_value || 0);
  const cashLoss = Number(summary?.true_cash_loss_value || 0);
  const acctAdj = Number(summary?.accounting_and_timing_value || 0);
  const cashPct = totalGap > 0 ? ((cashLoss / totalGap) * 100).toFixed(1) : '0.0';
  const acctPct = totalGap > 0 ? ((acctAdj / totalGap) * 100).toFixed(1) : '0.0';

  return (
    <>
      {/* 4 KPI Cards */}
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Provider Settlements</span>
            <span className="kpi-icon"><Landmark size={16} /></span>
          </div>
          <div className="kpi-value">{formatUSD(summary.provider_settlements_value)}</div>
          <div className="kpi-foot">
            <span>{formatNumber(summary.provider_total_tx)} settled payouts ({summary.period_label})</span>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Ledger Aug–Oct</span>
            <span className="kpi-icon"><BookOpenCheck size={16} /></span>
          </div>
          <div className="kpi-value">{formatUSD(summary.ledger_aug_oct_value)}</div>
          <div className="kpi-foot">
            <span>{formatNumber(summary.ledger_aug_oct_tx)} posted entries in close window</span>
          </div>
        </div>

        <div className="kpi-card accent">
          <div className="kpi-label-row">
            <span>Total Discrepancy</span>
            <span className="kpi-icon"><AlertTriangle size={16} /></span>
          </div>
          <div className="kpi-value">{formatUSD(summary.total_discrepancy_value)}</div>
          <div className="kpi-foot">
            <span>{formatNumber(summary.total_flagged_tx)} flagged transactions across 4 causes</span>
          </div>
        </div>

        <div className="kpi-card success">
          <div className="kpi-label-row">
            <span>Unexplained Balance</span>
            <span className="kpi-icon"><CheckCircle2 size={16} /></span>
          </div>
          <div className="kpi-value">{formatUSD(summary.unexplained_value)}</div>
          <div className="kpi-foot" style={{ color: '#6ee7b7' }}>
            <span>{summary.exact_match ? '100% reconciled to the cent' : 'Residual gap detected'}</span>
          </div>
        </div>
      </div>

      {/* Live Action Strip + Cash vs Accounting Split */}
      <div className="card">
        <div className="card-header" style={{ marginBottom: 8 }}>
          <div>
            <div className="card-title">True Cash Loss vs. Accounting &amp; Timing Adjustments</div>
            <div className="card-desc">
              All values queried live from <span className="mono">reconciliation.db</span> — only{' '}
              <strong style={{ color: '#fdba74' }}>{formatUSD(cashLoss)}</strong> left the company twice; the remaining{' '}
              <strong style={{ color: '#e4e4e7' }}>{formatUSD(acctAdj)}</strong> is unrecorded valid payouts, stale FX, and UTC cutoff shift.
            </div>
          </div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={onRunReconcile}
            disabled={reconciling}
          >
            <RefreshCw size={15} className={reconciling ? 'spinner' : ''} />
            <span>{reconciling ? 'Reconciling…' : 'Run Live Reconciliation'}</span>
          </button>
        </div>

        <div className="split-bar-track">
          <div
            className="split-bar-fill"
            style={{ width: `${cashPct}%`, background: '#f97316' }}
            title={`True Cash Loss: ${formatUSD(cashLoss)}`}
          />
          <div
            className="split-bar-fill"
            style={{ width: `${acctPct}%`, background: '#52525b' }}
            title={`Accounting & Timing: ${formatUSD(acctAdj)}`}
          />
        </div>

        <div className="legend-row">
          <div className="legend-item">
            <span className="legend-swatch" style={{ background: '#f97316' }} />
            <span>
              True Cash Paid Twice: <strong className="mono">{formatUSD(cashLoss)}</strong> ({cashPct}% ·{' '}
              {formatNumber(summary.true_cash_loss_customers)} unique customers)
            </span>
          </div>
          <div className="legend-item">
            <span className="legend-swatch" style={{ background: '#52525b' }} />
            <span>
              Missing Ledger + FX + UTC Cutoff: <strong className="mono">{formatUSD(acctAdj)}</strong> ({acctPct}%)
            </span>
          </div>
        </div>
      </div>

      {/* Charts */}
      <div className="grid-main-side">
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Discrepancy Breakdown by Root Cause</div>
              <div className="card-desc">Click any bar to inspect its flagged transactions in SQLite</div>
            </div>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => onNavigate('causes')}
            >
              Details <ArrowRight size={14} />
            </button>
          </div>
          <div style={{ width: '100%', height: 290 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={causes}
                margin={{ top: 10, right: 16, left: 6, bottom: 8 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#242731" vertical={false} />
                <XAxis
                  dataKey="title"
                  tick={{ fill: '#a1a1aa', fontSize: 11.5 }}
                  axisLine={{ stroke: '#323644' }}
                  tickLine={false}
                />
                <YAxis
                  tick={{ fill: '#71717a', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                  tickFormatter={(v) => `$${(v / 1000).toFixed(0)}k`}
                />
                <Tooltip content={<CustomTooltip />} cursor={{ fill: 'rgba(255,255,255,0.04)' }} />
                <Bar
                  dataKey="amount_value"
                  radius={[8, 8, 0, 0]}
                  cursor="pointer"
                  onClick={(entry) => {
                    if (entry?.cause_group) {
                      onFilterCause(entry.cause_group);
                    }
                  }}
                >
                  {causes.map((c) => (
                    <Cell key={c.cause_group} fill={CAUSE_COLORS[c.cause_group] || '#f97316'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Share of {formatUSD(summary.total_discrepancy_value)} Gap</div>
              <div className="card-desc">Exact proportional attribution</div>
            </div>
          </div>
          <div style={{ width: '100%', height: 195 }}>
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={causes}
                  dataKey="amount_value"
                  nameKey="title"
                  cx="50%"
                  cy="50%"
                  innerRadius={54}
                  outerRadius={82}
                  paddingAngle={2}
                  stroke="#09090b"
                  strokeWidth={2}
                >
                  {causes.map((c) => (
                    <Cell key={c.cause_group} fill={CAUSE_COLORS[c.cause_group] || '#f97316'} />
                  ))}
                </Pie>
                <Tooltip content={<CustomTooltip />} />
              </PieChart>
            </ResponsiveContainer>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 6 }}>
            {causes.map((c) => (
              <div
                key={c.cause_group}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  fontSize: 12.5,
                  cursor: 'pointer',
                }}
                onClick={() => onFilterCause(c.cause_group)}
              >
                <span style={{ display: 'flex', alignItems: 'center', gap: 8, color: '#d4d4d8' }}>
                  <span
                    className="legend-swatch"
                    style={{ background: CAUSE_COLORS[c.cause_group] || '#f97316' }}
                  />
                  {c.title}
                </span>
                <span className="mono" style={{ color: '#f4f4f5', fontWeight: 600 }}>
                  {c.share_pct}%
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Bottom Row: Clawback Warning Callout + Audit Run History */}
      <div className="grid-2">
        <div className="card" style={{ borderColor: 'rgba(239, 68, 68, 0.35)' }}>
          <div className="card-header" style={{ marginBottom: 10 }}>
            <div>
              <div className="danger-badge" style={{ marginBottom: 10 }}>
                <ShieldAlert size={13} /> Automated Clawback Blocked
              </div>
              <div className="card-title">Read-Only Risk Snapshot: scripts/clawback.py</div>
              <div className="card-desc">
                Execution is strictly prohibited. Querying <span className="mono">ledger.db</span> read-only shows massive false positives.
              </div>
            </div>
          </div>
          <div className="sub-split" style={{ marginBottom: 14 }}>
            <div className="sub-box" style={{ borderColor: 'rgba(239, 68, 68, 0.25)' }}>
              <div style={{ color: '#fca5a5', fontSize: 11, textTransform: 'uppercase' }}>False Positives</div>
              <div className="mono" style={{ fontSize: 20, fontWeight: 700, color: '#fff', marginTop: 3 }}>
                {formatNumber(summary.clawback_blocked.false_positive_customers)}
              </div>
            </div>
            <div className="sub-box" style={{ borderColor: 'rgba(239, 68, 68, 0.25)' }}>
              <div style={{ color: '#fca5a5', fontSize: 11, textTransform: 'uppercase' }}>Wrongly At Risk</div>
              <div className="mono" style={{ fontSize: 20, fontWeight: 700, color: '#fff', marginTop: 3 }}>
                {formatUSD(summary.clawback_blocked.total_at_risk_usd)}
              </div>
            </div>
          </div>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => onNavigate('remediation')}
          >
            Inspect Safety &amp; Remediation Tiers <ArrowRight size={14} />
          </button>
        </div>

        <div className="card">
          <div className="card-header" style={{ marginBottom: 12 }}>
            <div>
              <div className="card-title">Live Reconciliation Audit Log</div>
              <div className="card-desc">
                {formatNumber(summary.total_runs)} total SQLite runs recorded in <span className="mono">reconciliation_runs</span>
              </div>
            </div>
            <Clock size={16} style={{ color: '#71717a' }} />
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Trigger</th>
                  <th>Timestamp (UTC)</th>
                  <th className="text-right">Gap</th>
                  <th className="text-right">ms</th>
                </tr>
              </thead>
              <tbody>
                {(summary.recent_runs || []).slice(0, 5).map((run) => (
                  <tr key={run.id}>
                    <td className="mono" style={{ color: '#fdba74' }}>#{run.id}</td>
                    <td><span className="badge badge-grey">{run.trigger_source}</span></td>
                    <td className="mono" style={{ fontSize: 11.5, color: '#a1a1aa' }}>
                      {formatTimestamp(run.run_at)}
                    </td>
                    <td className="text-right mono">{formatUSD(run.total_discrepancy_usd)}</td>
                    <td className="text-right mono" style={{ color: '#a1a1aa' }}>{run.duration_ms}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </>
  );
}
