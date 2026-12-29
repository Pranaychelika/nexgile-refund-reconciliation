import { useState } from 'react';
import {
  ShieldAlert,
  Ban,
  ChevronDown,
  ChevronUp,
  CheckCircle2,
  AlertOctagon,
  Mail,
  FileText,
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
} from 'recharts';
import { formatNumber, formatTimestamp, formatUSD } from '../api';

function tierIcon(code) {
  if (code === 'urgent_contact') return <AlertOctagon size={17} style={{ color: '#f97316' }} />;
  if (code === 'contact') return <Mail size={17} style={{ color: '#f59e0b' }} />;
  return <FileText size={17} style={{ color: '#a1a1aa' }} />;
}

export default function RemediationView({ remediationData }) {
  const [expandedTier, setExpandedTier] = useState('urgent_contact');
  const [showSampleFp, setShowSampleFp] = useState(true);

  if (!remediationData) return null;
  const cb = remediationData.clawback_analysis;
  const actual = remediationData.actual_double_paid_total;
  const tiers = remediationData.tiers || [];

  const blastChartData = [
    {
      name: 'clawback.py Target (Blocked)',
      customers: cb.naive_target_customers,
      amount: cb.naive_total_charge_value,
      color: '#ef4444',
    },
    {
      name: 'Actual Double-Paid Customers',
      customers: actual.customers,
      amount: actual.amount_value,
      color: '#f97316',
    },
  ];

  return (
    <>
      {/* Prominent Automated Clawback Block Warning */}
      <div className="danger-banner">
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
          <div>
            <span className="danger-badge">
              <Ban size={13} /> Automated Clawback Blocked · Read-Only Analysis
            </span>
            <h2 style={{ fontSize: 21, fontWeight: 700, marginTop: 10, letterSpacing: '-0.02em' }}>
              DO NOT execute <span className="mono">{cb.script_path}</span>
            </h2>
            <p style={{ fontSize: 13.5, color: '#e4e4e7', marginTop: 5, maxWidth: 820, lineHeight: 1.55 }}>
              Read-only SQL reproduction proves Finance&apos;s proposed clawback script would falsely re-charge{' '}
              <strong>{formatNumber(cb.false_positives)} innocent repeat customers</strong> for{' '}
              <strong>{formatUSD(cb.naive_total_charge_value)}</strong> while missing{' '}
              <strong>all {formatNumber(cb.missed_actual_double_paid)} actually double-paid customers</strong>.
            </p>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span className="badge badge-green" style={{ padding: '7px 12px', fontSize: 12 }}>
              <CheckCircle2 size={14} /> Executed: {cb.executed ? 'YES' : 'NO (0 Runs)'}
            </span>
          </div>
        </div>

        <div className="danger-metrics">
          <div className="danger-metric">
            <div className="danger-metric-label">False-Positive Customers</div>
            <div className="danger-metric-value">{formatNumber(cb.false_positives)}</div>
          </div>
          <div className="danger-metric">
            <div className="danger-metric-label">Wrongly Charged Amount</div>
            <div className="danger-metric-value">{formatUSD(cb.naive_total_charge_value)}</div>
          </div>
          <div className="danger-metric">
            <div className="danger-metric-label">Overlap With Real Duplicates</div>
            <div className="danger-metric-value" style={{ color: '#fca5a5' }}>
              {formatNumber(cb.overlap_actual_double_paid)}
            </div>
          </div>
          <div className="danger-metric">
            <div className="danger-metric-label">Real Duplicates Missed</div>
            <div className="danger-metric-value" style={{ color: '#fdba74' }}>
              {formatNumber(cb.missed_actual_double_paid)} / {formatNumber(actual.customers)}
            </div>
          </div>
        </div>

        <ul className="risk-list">
          {(cb.risk_reasons || []).map((reason, idx) => (
            <li key={idx}>
              <ShieldAlert size={14} style={{ color: '#ef4444', marginTop: 2, flexShrink: 0 }} />
              <span>{reason}</span>
            </li>
          ))}
        </ul>
      </div>

      {/* Blast Radius Chart + Sample Innocent Repeat Customers */}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <div className="card-title">Blast Radius Comparison (USD)</div>
              <div className="card-desc">
                Wrongly targeted cumulative charges vs. true double-paid excess cash
              </div>
            </div>
          </div>
          <div style={{ width: '100%', height: 240 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={blastChartData}
                layout="vertical"
                margin={{ top: 8, right: 24, left: 10, bottom: 8 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#242731" horizontal={false} />
                <XAxis
                  type="number"
                  tick={{ fill: '#71717a', fontSize: 11 }}
                  tickFormatter={(v) => `$${(v / 1000).toFixed(0)}k`}
                />
                <YAxis
                  type="category"
                  dataKey="name"
                  width={175}
                  tick={{ fill: '#d4d4d8', fontSize: 11.5 }}
                />
                <Tooltip
                  formatter={(v) => [formatUSD(v), 'Amount']}
                  contentStyle={{
                    background: '#14151a',
                    border: '1px solid #323644',
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="amount" radius={[0, 8, 8, 0]}>
                  {blastChartData.map((item) => (
                    <Cell key={item.name} fill={item.color} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card">
          <div className="card-header" style={{ marginBottom: 10 }}>
            <div>
              <div className="card-title">Sample False-Positive Customers</div>
              <div className="card-desc">
                Top innocent repeat shoppers from read-only SQL on <span className="mono">ledger.db</span>
              </div>
            </div>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setShowSampleFp((s) => !s)}
            >
              {showSampleFp ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
            </button>
          </div>

          {showSampleFp && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Customer ID</th>
                    <th className="text-right">Valid Refunds</th>
                    <th className="text-right">Cumulative Charge</th>
                    <th>Real Dup?</th>
                  </tr>
                </thead>
                <tbody>
                  {(cb.sample_false_positives || []).slice(0, 6).map((fp) => (
                    <tr key={fp.customer_id}>
                      <td className="mono">{fp.customer_id}</td>
                      <td className="text-right mono">{fp.posted_refund_count}</td>
                      <td className="text-right mono" style={{ color: '#fca5a5' }}>
                        {formatUSD(fp.cumulative_ledger_usd)}
                      </td>
                      <td>
                        <span className="badge badge-green">
                          {fp.is_actual_double_refund ? 'Yes' : 'No (Innocent)'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* 3 Customer Remediation Tiers */}
      <div className="card-header" style={{ marginBottom: -6, marginTop: 4 }}>
        <div>
          <div className="card-title" style={{ fontSize: 17 }}>
            Customer Remediation Tiers ({formatNumber(actual.customers)} Real Double-Paid Customers · {formatUSD(actual.amount_value)})
          </div>
          <div className="card-desc">
            Zero silent auto-charges allowed ({actual.silent_auto_charges_allowed}). Click any tier to inspect its exact customer list from SQLite.
          </div>
        </div>
      </div>

      <div className="grid-3">
        {tiers.map((tier) => {
          const isUrgent = tier.tier_code === 'urgent_contact';
          const isContact = tier.tier_code === 'contact';
          const isExpanded = expandedTier === tier.tier_code;
          return (
            <div
              key={tier.tier_code}
              className={`tier-card ${isUrgent ? 'urgent' : isContact ? 'contact' : ''}`}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  {tierIcon(tier.tier_code)}
                  <span style={{ fontWeight: 700, fontSize: 14.5 }}>{tier.label}</span>
                </div>
                <span className={`badge ${isUrgent ? 'badge-orange' : isContact ? 'badge-amber' : 'badge-grey'}`}>
                  {tier.share_pct}%
                </span>
              </div>

              <div>
                <div className="mono" style={{ fontSize: 28, fontWeight: 700, color: '#fff' }}>
                  {formatUSD(tier.amount_value)}
                </div>
                <div style={{ fontSize: 12.5, color: '#a1a1aa', marginTop: 2 }}>
                  <strong style={{ color: '#e4e4e7' }}>{formatNumber(tier.customers)} customers</strong> · Range{' '}
                  <span className="mono">{formatUSD(tier.min_usd)} – {formatUSD(tier.max_usd)}</span>
                </div>
              </div>

              <div className="sub-box" style={{ background: '#09090b' }}>
                <div style={{ fontSize: 11, color: '#fdba74', textTransform: 'uppercase', fontWeight: 600 }}>
                  Recommended Action: {tier.action_label}
                </div>
                <p style={{ fontSize: 12.2, color: '#d4d4d8', marginTop: 4, lineHeight: 1.5 }}>
                  {tier.policy_detail}
                </p>
              </div>

              <button
                type="button"
                className="btn btn-secondary"
                style={{ marginTop: 'auto' }}
                onClick={() => setExpandedTier(isExpanded ? '' : tier.tier_code)}
              >
                <span>{isExpanded ? 'Hide' : 'View'} {formatNumber(tier.customers)} Customers</span>
                {isExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
              </button>
            </div>
          );
        })}
      </div>

      {/* Expanded Customer List Table for Selected Tier */}
      {expandedTier && (() => {
        const selected = tiers.find((t) => t.tier_code === expandedTier);
        if (!selected) return null;
        return (
          <div className="card">
            <div className="card-header">
              <div>
                <div className="card-title">
                  {selected.label} — Customer List ({formatNumber(selected.customers)} customers · {formatUSD(selected.amount_value)})
                </div>
                <div className="card-desc">
                  Exact duplicate payout rows queried live from <span className="mono">flagged_transactions</span>
                </div>
              </div>
              <button type="button" className="btn btn-ghost" onClick={() => setExpandedTier('')}>
                Close
              </button>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Customer ID</th>
                    <th>Order ID</th>
                    <th>Provider TX ID</th>
                    <th>Settled At (UTC)</th>
                    <th>Settlement File</th>
                    <th className="text-right">Duplicate Cash</th>
                  </tr>
                </thead>
                <tbody>
                  {(selected.customer_rows || []).map((row) => (
                    <tr key={row.provider_tx_id}>
                      <td className="mono" style={{ fontWeight: 600 }}>{row.customer_id}</td>
                      <td className="mono" style={{ color: '#fdba74' }}>{row.order_id}</td>
                      <td className="mono" style={{ fontSize: 11.5, color: '#a1a1aa' }}>{row.provider_tx_id}</td>
                      <td className="mono" style={{ fontSize: 11.5, color: '#a1a1aa' }}>
                        {formatTimestamp(row.settled_at_utc)}
                      </td>
                      <td className="mono" style={{ fontSize: 11.5 }}>{row.settlement_file}</td>
                      <td className="text-right mono" style={{ fontWeight: 700 }}>
                        {formatUSD(row.duplicate_usd)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        );
      })()}
    </>
  );
}
