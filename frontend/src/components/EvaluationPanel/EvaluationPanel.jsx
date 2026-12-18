import { useEffect, useState } from 'react'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { getForecastEvaluation } from '../../api/priceApi'
import { formatNumber, formatUnit, showDate } from '../../utils/format'

const MODEL_LINES = [
  { key: 'actual', name: 'Giá thực tế', color: '#22c55e', width: 2.5, dash: undefined },
  { key: 'Linear Regression', name: 'Linear Regression', color: '#38bdf8', width: 1.8, dash: undefined },
  { key: 'LSTM', name: 'LSTM', color: '#f59e0b', width: 2, dash: undefined },
  { key: 'Random Forest', name: 'Random Forest', color: '#a855f7', width: 1.6, dash: '4 3' },
  { key: 'XGBoost', name: 'XGBoost', color: '#f43f5e', width: 1.6, dash: '4 3' },
]

export default function EvaluationPanel({ productId, unit }) {
  const [evalData, setEvalData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    getForecastEvaluation(productId, 30)
      .then(res => {
        if (!cancelled) setEvalData(res)
      })
      .catch(err => {
        if (!cancelled) setError(err.message)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [productId])

  if (loading && !evalData) {
    return (
      <section className="panel">
        <header className="panel-head"><h2>Đánh giá hiệu năng & Đối chiếu Thực tế vs. Dự báo</h2></header>
        <p className="note" style={{ padding: '16px' }}>Đang tải dữ liệu đánh giá mô hình...</p>
      </section>
    )
  }

  if (error || !evalData) {
    return (
      <section className="panel">
        <header className="panel-head"><h2>Đánh giá hiệu năng & Đối chiếu Thực tế vs. Dự báo</h2></header>
        <p className="note" style={{ padding: '16px' }}>{error ?? 'Không tải được dữ liệu đánh giá.'}</p>
      </section>
    )
  }

  const { metrics = [], actual_vs_predicted: series = [] } = evalData
  const unitLabel = formatUnit(unit)
  const chartData = series.map(item => ({
    ...item,
    shortDate: showDate(item.date).slice(0, 5),
  }))

  return (
    <>
      {metrics.length > 0 && (
        <section className="panel">
          <header className="panel-head">
            <h2>Bảng chỉ số sai số Walk-Forward (75 folds)</h2>
          </header>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>Mô hình</th>
                  <th>Phương pháp</th>
                  <th className="num">MAE ({unitLabel})</th>
                  <th className="num">RMSE ({unitLabel})</th>
                  <th className="num">MAPE (%)</th>
                  <th className="num">MAE trước cải tiến (Raw)</th>
                </tr>
              </thead>
              <tbody>
                {metrics.map(m => (
                  <tr key={m.model}>
                    <td><strong>{m.model}</strong></td>
                    <td>{m.mode.includes('Differencing') ? 'Sai phân (Δyₜ)' : 'Giá gốc (Raw)'}</td>
                    <td className="num">{formatNumber(m.mae)}</td>
                    <td className="num">{formatNumber(m.rmse)}</td>
                    <td className="num">{m.mape.toFixed(2)}%</td>
                    <td className="num">{m.raw_mae != null ? formatNumber(m.raw_mae) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="panel">
        <header className="panel-head">
          <h2>Biểu đồ đối chiếu Giá thực tế vs. Giá dự báo ({unitLabel})</h2>
        </header>
        {chartData.length > 0 ? (
          <div style={{ width: '100%', height: 320, padding: '12px 16px 8px 0' }}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData} margin={{ top: 10, right: 20, left: 12, bottom: 5 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148, 163, 184, 0.2)" />
                <XAxis dataKey="shortDate" tick={{ fontSize: 12 }} />
                <YAxis
                  domain={['auto', 'auto']}
                  tickFormatter={v => formatNumber(v)}
                  tick={{ fontSize: 12 }}
                  width={70}
                />
                <Tooltip
                  formatter={(value, name) => [`${formatNumber(value)} ${unitLabel}`, name]}
                  labelFormatter={(_, payload) =>
                    payload?.[0]?.payload?.date ? `Ngày: ${showDate(payload[0].payload.date)}` : ''
                  }
                />
                <Legend />
                {MODEL_LINES.map(line => (
                  <Line
                    key={line.key}
                    type="monotone"
                    dataKey={line.key}
                    name={line.name}
                    stroke={line.color}
                    strokeWidth={line.width}
                    strokeDasharray={line.dash}
                    dot={false}
                    isAnimationActive={false}
                    connectNulls
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <p className="note" style={{ padding: '16px' }}>
            Chưa đủ dữ liệu trùng khớp ngày giữa giá thực tế và dự báo cho sản phẩm này.
          </p>
        )}
      </section>
    </>
  )
}
