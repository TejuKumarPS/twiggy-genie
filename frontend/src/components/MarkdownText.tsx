import type { ReactNode } from 'react'

interface MarkdownTextProps {
  text: string
}

function renderInline(line: string, keyPrefix: string): ReactNode[] {
  const parts: ReactNode[] = []
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g
  let lastIndex = 0
  let match: RegExpExecArray | null
  let tokenIdx = 0

  while ((match = pattern.exec(line)) !== null) {
    if (match.index > lastIndex) {
      parts.push(line.slice(lastIndex, match.index))
    }
    const token = match[0]
    if (token.startsWith('**') && token.endsWith('**')) {
      parts.push(<strong key={`${keyPrefix}-b-${tokenIdx}`}>{token.slice(2, -2)}</strong>)
    } else if (token.startsWith('`') && token.endsWith('`')) {
      parts.push(<code key={`${keyPrefix}-c-${tokenIdx}`}>{token.slice(1, -1)}</code>)
    }
    lastIndex = match.index + token.length
    tokenIdx += 1
  }
  if (lastIndex < line.length) {
    parts.push(line.slice(lastIndex))
  }
  return parts
}

function isTableSeparator(line: string): boolean {
  return /^\|?[\s:-]+\|[\s|:-]+\|?$/.test(line.trim())
}

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim())
}

export function MarkdownText({ text }: MarkdownTextProps) {
  const lines = text.split('\n')
  const blocks: ReactNode[] = []
  let i = 0

  while (i < lines.length) {
    const trimmed = lines[i].trim()
    if (!trimmed) {
      i += 1
      continue
    }

    if (
      trimmed.includes('|') &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1])
    ) {
      const headers = splitTableRow(lines[i])
      i += 2
      const rows: string[][] = []
      while (i < lines.length && lines[i].trim().includes('|')) {
        rows.push(splitTableRow(lines[i]))
        i += 1
      }
      blocks.push(
        <div className="md-table-wrap" key={`tbl-${i}`}>
          <table className="md-table">
            <thead>
              <tr>
                {headers.map((header, hIdx) => (
                  <th key={`h-${hIdx}`}>{renderInline(header, `th-${i}-${hIdx}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rIdx) => (
                <tr key={`r-${rIdx}`}>
                  {headers.map((_, cIdx) => (
                    <td key={`c-${cIdx}`}>
                      {renderInline(row[cIdx] ?? '', `td-${i}-${rIdx}-${cIdx}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      )
      continue
    }

    if (/^[-*•]\s+/.test(trimmed)) {
      const items: string[] = []
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*•]\s+/, ''))
        i += 1
      }
      blocks.push(
        <ul key={`ul-${i}`}>
          {items.map((item, idx) => (
            <li key={`li-${idx}`}>{renderInline(item, `li-${i}-${idx}`)}</li>
          ))}
        </ul>,
      )
      continue
    }

    blocks.push(<p key={`p-${i}`}>{renderInline(lines[i], `p-${i}`)}</p>)
    i += 1
  }

  return <div className="md-content">{blocks}</div>
}
