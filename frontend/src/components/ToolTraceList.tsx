import type { ToolTraceEntry } from '../api'

interface ToolTraceListProps {
  entries: ToolTraceEntry[]
}

export function ToolTraceList({ entries }: ToolTraceListProps) {
  if (entries.length === 0) {
    return null
  }

  const totalMs = entries.reduce((sum, entry) => sum + entry.duration_ms, 0)
  const hasIssue = entries.some((entry) => entry.outcome !== 'ok')

  return (
    <details className="trace-box" open={hasIssue}>
      <summary>
        {entries.length} tool {entries.length === 1 ? 'call' : 'calls'} · {totalMs.toFixed(0)} ms
        {hasIssue ? ' · attention needed' : ''}
      </summary>
      <ul className="trace-list">
        {entries.map((entry, idx) => (
          <li className="trace-item" key={`${entry.tool_name}-${idx}`}>
            <div className="trace-main">
              <span className={`trace-badge ${entry.outcome}`}>{entry.outcome}</span>
              <span className="trace-tool">{entry.tool_name}</span>
              <span>{entry.summary}</span>
              {entry.error_code ? <span className="code-chip">{entry.error_code}</span> : null}
            </div>
            <span className="trace-duration">{entry.duration_ms.toFixed(0)} ms</span>
          </li>
        ))}
      </ul>
    </details>
  )
}
