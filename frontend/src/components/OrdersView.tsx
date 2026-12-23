import { useCallback, useEffect, useState } from 'react'
import {
  ApiError,
  cancelOrder,
  formatInr,
  listOrders,
  trackOrder,
  type OrderSummaryItem,
  type OrderTrackingResponse,
} from '../api'

interface OrdersViewProps {
  token: string
  onUnauthorized: () => void
}

const PROGRESS_STAGES = [
  'PLACED',
  'ACCEPTED',
  'PREPARING',
  'OUT_FOR_DELIVERY',
  'DELIVERED',
] as const

const TERMINAL_STATUSES = new Set(['DELIVERED', 'CANCELLED'])
const CANCELLABLE_STATUSES = new Set(['PLACED', 'ACCEPTED'])

function statusPillClass(status: string): string {
  if (status === 'DELIVERED') {
    return 'status-pill delivered'
  }
  if (status === 'CANCELLED') {
    return 'status-pill cancelled'
  }
  return 'status-pill'
}

function formatTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) {
    return iso
  }
  return date.toLocaleTimeString('en-IN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

export function OrdersView({ token, onUnauthorized }: OrdersViewProps) {
  const [orders, setOrders] = useState<OrderSummaryItem[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<OrderTrackingResponse | null>(null)
  const [loadingList, setLoadingList] = useState(true)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [confirmingCancel, setConfirmingCancel] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)

  const handleApiError = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          onUnauthorized()
          return
        }
        setError(err)
      } else {
        setError(new ApiError(0, 'NETWORK_ERROR', 'Unable to reach the server.'))
      }
    },
    [onUnauthorized],
  )

  const refreshList = useCallback(async () => {
    setLoadingList(true)
    try {
      const resp = await listOrders(token)
      setOrders(resp.orders)
      setSelectedId((current) => current ?? resp.orders[0]?.id ?? null)
    } catch (err) {
      handleApiError(err)
    } finally {
      setLoadingList(false)
    }
  }, [token, handleApiError])

  const refreshDetail = useCallback(
    async (orderId: string, silent = false) => {
      if (!silent) {
        setLoadingDetail(true)
      }
      try {
        const tracked = await trackOrder(token, orderId)
        setDetail(tracked)
        setOrders((prev) =>
          prev.map((item) => (item.id === tracked.id ? { ...item, status: tracked.status } : item)),
        )
      } catch (err) {
        handleApiError(err)
      } finally {
        if (!silent) {
          setLoadingDetail(false)
        }
      }
    },
    [token, handleApiError],
  )

  useEffect(() => {
    let cancelled = false
    listOrders(token)
      .then((resp) => {
        if (cancelled) {
          return
        }
        setOrders(resp.orders)
        setSelectedId((current) => current ?? resp.orders[0]?.id ?? null)
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          handleApiError(err)
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingList(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [token, handleApiError])

  useEffect(() => {
    if (!selectedId) {
      return
    }
    let cancelled = false
    trackOrder(token, selectedId)
      .then((tracked) => {
        if (cancelled) {
          return
        }
        setDetail(tracked)
        setConfirmingCancel(false)
        setError(null)
        setOrders((prev) =>
          prev.map((item) => (item.id === tracked.id ? { ...item, status: tracked.status } : item)),
        )
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          handleApiError(err)
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingDetail(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [token, selectedId, handleApiError])

  // Poll non-terminal orders every 10 seconds to reflect simulator progression.
  useEffect(() => {
    if (!selectedId || !detail || detail.id !== selectedId) {
      return
    }
    if (TERMINAL_STATUSES.has(detail.status)) {
      return
    }
    const interval = window.setInterval(() => {
      void refreshDetail(selectedId, true)
    }, 10_000)
    return () => window.clearInterval(interval)
  }, [selectedId, detail, refreshDetail])

  async function handleCancel() {
    if (!detail) {
      return
    }
    setCancelling(true)
    setError(null)
    try {
      const updated = await cancelOrder(token, detail.id)
      setDetail(updated)
      setConfirmingCancel(false)
      setOrders((prev) =>
        prev.map((item) => (item.id === updated.id ? { ...item, status: updated.status } : item)),
      )
    } catch (err) {
      setConfirmingCancel(false)
      handleApiError(err)
      if (selectedId) {
        void refreshDetail(selectedId, true)
      }
    } finally {
      setCancelling(false)
    }
  }

  const stageIndex = detail
    ? PROGRESS_STAGES.indexOf(detail.status as (typeof PROGRESS_STAGES)[number])
    : -1

  return (
    <main className="orders-page">
      <section className="panel order-detail-pad" aria-label="Your Orders">
        <div className="cart-header">
          <div>
            <h2>Orders</h2>
            <span className="cart-meta">Newest first · auto-refreshes active orders every 10s</span>
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void refreshList()}>
            Refresh
          </button>
        </div>

        <div className="cart-body">
          {loadingList ? (
            <div className="cart-empty">Loading orders…</div>
          ) : orders.length === 0 ? (
            <div className="cart-empty">No orders placed in this session yet.</div>
          ) : (
            <ul className="orders-list">
              {orders.map((order) => (
                <li key={order.id}>
                  <button
                    type="button"
                    className={`order-row-btn${selectedId === order.id ? ' selected' : ''}`}
                    onClick={() => setSelectedId(order.id)}
                  >
                    <div className="order-row-top">
                      <span>{order.restaurant_name}</span>
                      <span className={statusPillClass(order.status)}>{order.status}</span>
                    </div>
                    <div className="cart-meta">
                      {order.item_count} item(s) · {formatInr(order.total_inr)} ·{' '}
                      {formatTime(order.placed_at)}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <section className="panel order-detail-pad" aria-label="Order Details">
        {error ? (
          <div className="alert alert-error" role="alert" style={{ marginTop: 0, marginBottom: '0.75rem' }}>
            <strong>{error.message}</strong>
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

        {loadingDetail && !detail ? (
          <div className="cart-empty">Loading tracking details…</div>
        ) : !detail ? (
          <div className="cart-empty">Select an order to view its status timeline.</div>
        ) : (
          <div>
            <div className="receipt-header">
              <div>
                <h2 style={{ margin: 0, fontSize: '1.1rem' }}>
                  {detail.restaurant.name}{' '}
                  <span className="receipt-sub">({detail.restaurant.id})</span>
                </h2>
                <div className="cart-meta">
                  Order ID: <code>{detail.id}</code>
                </div>
              </div>
              <span className={statusPillClass(detail.status)}>{detail.status}</span>
            </div>

            {detail.status !== 'CANCELLED' ? (
              <div className="stage-bar" aria-label="Order progress">
                {PROGRESS_STAGES.map((stage, idx) => {
                  const cls =
                    idx < stageIndex ? 'done' : idx === stageIndex ? 'current' : ''
                  return (
                    <div key={stage} className={`stage-step ${cls}`}>
                      {stage.replaceAll('_', ' ')}
                    </div>
                  )
                })}
              </div>
            ) : (
              <div className="alert alert-error">
                This order is cancelled and will not resume progression.
              </div>
            )}

            <p className="cart-meta">
              Placed at {formatTime(detail.placed_at)} · ETA ~{detail.eta_minutes} min
              {detail.next_status
                ? ` · Next: ${detail.next_status} (in ~${detail.estimated_minutes_to_next ?? '?'} min)`
                : ' · Terminal status'}
            </p>

            <ul className="receipt-items">
              {detail.items.map((item) => (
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
              <span>Total</span>
              <span>{formatInr(detail.total_inr)}</span>
            </div>

            {CANCELLABLE_STATUSES.has(detail.status) ? (
              <div className="receipt-actions">
                {confirmingCancel ? (
                  <>
                    <span className="check-warn">Cancel this order permanently?</span>
                    <div style={{ display: 'flex', gap: '0.5rem' }}>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={cancelling}
                        onClick={() => setConfirmingCancel(false)}
                      >
                        Keep order
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={cancelling}
                        onClick={() => void handleCancel()}
                      >
                        {cancelling ? 'Cancelling…' : 'Confirm cancellation'}
                      </button>
                    </div>
                  </>
                ) : (
                  <button
                    type="button"
                    className="btn btn-danger-outline btn-sm"
                    onClick={() => setConfirmingCancel(true)}
                  >
                    Cancel order
                  </button>
                )}
              </div>
            ) : null}

            <h3 style={{ margin: '1.1rem 0 0.35rem', fontSize: '0.92rem' }}>Status timeline</h3>
            <ul className="timeline">
              {detail.events.map((evt) => (
                <li key={evt.id}>
                  <span>
                    {evt.old_status ? `${evt.old_status} → ` : ''}
                    <strong>{evt.new_status}</strong>
                  </span>
                  <span className="cart-meta">{formatTime(evt.occurred_at)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
    </main>
  )
}
