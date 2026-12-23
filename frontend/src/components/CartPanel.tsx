import { ApiError, formatInr, type CartView } from '../api'

interface CartPanelProps {
  cart: CartView | null
  loading: boolean
  mutatingDishId: string | null
  error: ApiError | null
  chatBusy: boolean
  drawerOpen: boolean
  onCloseDrawer: () => void
  onUpdateQty: (dishId: string, quantity: number) => void
  onRemoveItem: (dishId: string) => void
  onRequestPreview: () => void
}

export function CartPanel({
  cart,
  loading,
  mutatingDishId,
  error,
  chatBusy,
  drawerOpen,
  onCloseDrawer,
  onUpdateQty,
  onRemoveItem,
  onRequestPreview,
}: CartPanelProps) {
  const hasItems = Boolean(cart && cart.items.length > 0)

  return (
    <>
      <div
        className={`drawer-backdrop${drawerOpen ? ' open' : ''}`}
        aria-hidden="true"
        onClick={onCloseDrawer}
      />
      <aside
        className={`panel cart-panel cart-panel-desktop${drawerOpen ? ' open' : ''}`}
        aria-label="Live Cart"
      >
        <div className="cart-header">
          <div>
            <h2>Your Cart</h2>
            <span className="cart-meta">
              {cart ? `v${cart.version} · ${cart.item_count} item(s)` : 'Authoritative server cart'}
            </span>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm mobile-close-btn"
            aria-label="Close cart drawer"
            onClick={onCloseDrawer}
          >
            Close
          </button>
        </div>

        {error ? (
          <div className="alert alert-error" role="alert">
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

        <div className="cart-body">
          {loading && !cart ? (
            <div className="cart-empty">Loading cart…</div>
          ) : !hasItems || !cart ? (
            <div className="cart-empty">
              Your cart is empty. Ask Genie to search restaurants and add eligible dishes.
            </div>
          ) : (
            <>
              {cart.restaurant ? (
                <div className="cart-restaurant">
                  <strong>{cart.restaurant.name}</strong>{' '}
                  <span className="cart-meta">({cart.restaurant.id})</span>
                  <div className="cart-meta">
                    {cart.restaurant.city} ·{' '}
                    {cart.restaurant.is_open ? 'Open' : 'Closed (unavailable)'}
                    {cart.eta_minutes !== null ? ` · ETA ~${cart.eta_minutes} min` : ''}
                  </div>
                </div>
              ) : null}

              <ul className="cart-items">
                {cart.items.map((item) => {
                  const busy = mutatingDishId === item.dish_id
                  return (
                    <li key={item.dish_id} className="cart-item">
                      <div className="cart-item-top">
                        <span>{item.name}</span>
                        <span>{formatInr(item.line_total)}</span>
                      </div>
                      <div className="cart-item-sub">
                        {item.dish_id} · {formatInr(item.unit_price)} each · {item.veg_type}
                        {item.jain_friendly ? ' · jain' : ''}
                      </div>
                      <div className="cart-item-controls">
                        <div className="qty-stepper" role="group" aria-label={`Quantity for ${item.name}`}>
                          <button
                            type="button"
                            aria-label={`Decrease quantity for ${item.name}`}
                            disabled={busy || item.quantity <= 1}
                            onClick={() => onUpdateQty(item.dish_id, item.quantity - 1)}
                          >
                            −
                          </button>
                          <span>{item.quantity}</span>
                          <button
                            type="button"
                            aria-label={`Increase quantity for ${item.name}`}
                            disabled={busy || item.quantity >= 100}
                            onClick={() => onUpdateQty(item.dish_id, item.quantity + 1)}
                          >
                            +
                          </button>
                        </div>
                        <button
                          type="button"
                          className="btn btn-danger-outline btn-sm"
                          disabled={busy}
                          onClick={() => onRemoveItem(item.dish_id)}
                        >
                          Remove
                        </button>
                      </div>
                    </li>
                  )
                })}
              </ul>
            </>
          )}
        </div>

        <div className="cart-footer">
          <div className="cart-total-row">
            <span>Subtotal</span>
            <span>{cart ? formatInr(cart.subtotal_inr) : '₹0'}</span>
          </div>
          <p className="cart-note">
            Totals are authoritative from PostgreSQL (no hidden fees or taxes). To replace a dish,
            ask Genie in chat.
          </p>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!hasItems || chatBusy || mutatingDishId !== null}
            onClick={() => {
              onCloseDrawer()
              onRequestPreview()
            }}
          >
            Preview order in chat
          </button>
        </div>
      </aside>
    </>
  )
}
