import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import {
  ApiError,
  type AgentUsage,
  type ConstraintReceipt,
  type ToolTraceEntry,
  type UserProfile,
} from '../api'
import { ConstraintReceiptCard } from './ConstraintReceiptCard'
import { MarkdownText } from './MarkdownText'
import { ToolTraceList } from './ToolTraceList'

export interface ChatEntry {
  id: string
  role: 'user' | 'assistant'
  text: string
  toolTrace?: ToolTraceEntry[]
  receipt?: ConstraintReceipt | null
  usage?: AgentUsage | null
}

interface ChatPanelProps {
  profile: UserProfile
  messages: ChatEntry[]
  sending: boolean
  error: ApiError | null
  activeConfirmationId: string | null
  onSend: (message: string) => void
  onDismissError: () => void
}

function formatUsage(usage: AgentUsage): string {
  const seconds = (usage.total_latency_ms / 1000).toFixed(1)
  const tokens =
    usage.total_tokens !== null ? `${usage.total_tokens.toLocaleString('en-IN')} tok` : 'n/a tok'
  return `${usage.model} · ${seconds}s · ${tokens}`
}

export function ChatPanel({
  profile,
  messages,
  sending,
  error,
  activeConfirmationId,
  onSend,
  onDismissError,
}: ChatPanelProps) {
  const [draft, setDraft] = useState('')
  const bottomRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, sending])

  const starters = [
    `Find ${profile.diet === 'jain' ? 'Jain-friendly ' : ''}restaurants in ${profile.city}`,
    `Show top-rated South Indian places in ${profile.city}`,
    'View my cart',
    'Preview my order',
  ]

  function submitDraft() {
    const cleaned = draft.trim()
    if (!cleaned || sending) {
      return
    }
    setDraft('')
    onSend(cleaned)
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    submitDraft()
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      submitDraft()
    }
  }

  return (
    <section className="panel chat-panel" aria-label="Chat with Twiggy Genie">
      <div className="chat-messages">
        {messages.length === 0 ? (
          <div className="empty-chat">
            <h2>What are you craving in {profile.city}?</h2>
            <p>
              Ask in English, Hindi, or Hinglish. All diet, allergen, price, and confirmation checks
              run deterministically through authenticated MCP tools.
            </p>
            <div className="starter-grid">
              {starters.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={sending}
                  onClick={() => onSend(prompt)}
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((entry) => (
            <div key={entry.id} className={`msg-row ${entry.role}`}>
              <div className={`msg-bubble ${entry.role}`}>
                {entry.role === 'assistant' ? (
                  <MarkdownText text={entry.text} />
                ) : (
                  <span>{entry.text}</span>
                )}
              </div>

              {entry.toolTrace && entry.toolTrace.length > 0 ? (
                <ToolTraceList entries={entry.toolTrace} />
              ) : null}

              {entry.receipt ? (
                <ConstraintReceiptCard
                  receipt={entry.receipt}
                  isActive={activeConfirmationId === entry.receipt.confirmation_id}
                  disabled={sending}
                  onConfirm={() => onSend('Yes')}
                />
              ) : null}

              {entry.usage ? <span className="usage-caption">{formatUsage(entry.usage)}</span> : null}
            </div>
          ))
        )}

        {sending ? (
          <div className="thinking-row" role="status" aria-live="polite">
            <span className="spinner" aria-hidden="true" />
            Genie is running MCP tools…
          </div>
        ) : null}

        {error ? (
          <div className="alert alert-error" role="alert">
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: '0.5rem' }}>
              <strong>{error.message}</strong>
              <button type="button" className="btn btn-ghost btn-sm" onClick={onDismissError}>
                Dismiss
              </button>
            </div>
            <div className="reason-list">
              {error.reasonCodes.length > 0 ? (
                error.reasonCodes.map((code) => (
                  <span key={code} className="code-chip">
                    {code}
                  </span>
                ))
              ) : (
                <span className="code-chip">{error.code}</span>
              )}
            </div>
          </div>
        ) : null}

        <div ref={bottomRef} />
      </div>

      <div className="chat-composer">
        <form className="composer-form" onSubmit={handleSubmit}>
          <textarea
            className="composer-input"
            aria-label="Message Twiggy Genie"
            placeholder="Ask for a dish, edit quantity ('make it two'), or reply 'yes' to confirm…"
            value={draft}
            rows={1}
            disabled={sending}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          <button type="submit" className="btn btn-primary" disabled={sending || !draft.trim()}>
            Send
          </button>
        </form>
      </div>
    </section>
  )
}
