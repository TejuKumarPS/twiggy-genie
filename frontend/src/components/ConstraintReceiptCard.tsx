import { useEffect, useState } from 'react'
import { formatInr, type ConstraintReceipt } from '../api'

interface ConstraintReceiptCardProps {
  receipt: ConstraintReceipt
  isActive: boolean
  disabled: boolean
  onConfirm: () => void
}

function formatRemaining(ms: number): string {
  if (ms <= 0) {
    return 'Expired'
  }
  const totalSeconds = Math.ceil(ms / 1000)
  const mins = Math.floor(totalSeconds / 60)
  const secs = totalSeconds % 60
  return mins > 0 ? `Expires in ${mins}m ${secs}s` : `Expires in ${secs}s`
}

function formatAckLabel(code: string): string {
  if (code === 'high_value') {
    return 'High-value order (> ₹2,000) approval required'
  }
  if (code === 'budget_exceeded') {
    return 'Order exceeds your saved profile budget'
  }
  return code
}

export function ConstraintReceiptCard({
  receipt,
  isActive,
  disabled,
  onConfirm,
}: ConstraintReceiptCardProps) {
  const [nowMs, setNowMs] = useState(() => Date.now())

  useEffect(() => {
    const timer = window.setInterval(() => {
      setNowMs(Date.now())
    }, 1000)
    return () => window.clearInterval(timer)
  }, [])

  const expiresMs = Date.parse(receipt.expires_at)
  const remainingMs = Number.isFinite(expiresMs) ? expiresMs - nowMs : 0
  const expired = remainingMs <= 0
  const canConfirm = isActive && receipt.orderable && !expired && !disabled

  return (
    <section className="receipt-card" aria-label="Constraint Receipt">
      <div className="receipt-header">
        <div>
          <span className="receipt-eyebrow">SafeCart Constraint Receipt</span>
          <h3 className="receipt-title">
            {receipt.restaurant_name}{' '}
            <span className="receipt-sub">({receipt.restaurant_id})</span>
          </h3>
          <span className="receipt-sub">{receipt.city}</span>
        </div>
        <span className={`expiry-badge${expired ? ' expired' : ''}`}>
          {isActive ? formatRemaining(remainingMs) : 'Superseded'}
        </span>
      </div>

      <ul className="receipt-items">
        {receipt.items.map((item) => (
          <li key={item.dish_id}>
            <span>
              {item.quantity} × {item.name}{' '}
              <span className="receipt-sub">({item.dish_id})</span>
            </span>
            <span>{formatInr(item.line_total)}</span>
          </li>
        ))}
      </ul>

      <div className="receipt-total">
        <span>Subtotal · ETA ~{receipt.eta_minutes} min</span>
        <span>{formatInr(receipt.subtotal)}</span>
      </div>

      <ul className="receipt-checks">
        <li className="check-ok">✓ Diet policy checked: {receipt.diet_policy}</li>
        <li className="check-ok">
          ✓ Declared allergens checked:{' '}
          {receipt.declared_allergens.length > 0
            ? receipt.declared_allergens.join(', ')
            : 'none declared'}
        </li>
        {receipt.required_acknowledgements.length === 0 ? (
          <li className="check-ok">✓ No extra budget or high-value acknowledgement required</li>
        ) : (
          receipt.required_acknowledgements.map((ack) => {
            const missing = receipt.missing_acknowledgements.includes(ack)
            return (
              <li key={ack} className={missing ? 'check-warn' : 'check-ok'}>
                {missing ? '⚠ ' : '✓ '}
                {formatAckLabel(ack)}
                {missing ? ' (pending)' : ' (acknowledged)'}
              </li>
            )
          })
        )}
      </ul>

      {/* Always render deterministic backend disclaimer verbatim, never model prose. */}
      <div className="disclaimer-box" role="note">
        {receipt.allergen_disclaimer}
      </div>

      <div className="receipt-actions">
        <span className="receipt-sub">
          {!isActive
            ? 'This preview is no longer active.'
            : expired
              ? 'Ask Genie to preview again to refresh confirmation.'
              : receipt.missing_acknowledgements.length > 0
                ? 'Reply in chat to acknowledge before ordering.'
                : 'Confirmation ID bound to current cart & profile.'}
        </span>
        {isActive ? (
          <button
            type="button"
            className="btn btn-primary"
            disabled={!canConfirm}
            onClick={onConfirm}
          >
            Confirm order
          </button>
        ) : null}
      </div>
    </section>
  )
}
