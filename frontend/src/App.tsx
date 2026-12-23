import { useCallback, useEffect, useState } from 'react'
import {
  ApiError,
  formatInr,
  getCart,
  removeCartItem,
  sendChat,
  updateCartItem,
  type CartView,
  type UserProfile,
} from './api'
import { CartPanel } from './components/CartPanel'
import { ChatPanel, type ChatEntry } from './components/ChatPanel'
import { OnboardingView } from './components/OnboardingView'
import { OrdersView } from './components/OrdersView'

const STORAGE_KEY = 'twiggy_genie_session_v1'

interface SavedSession {
  token: string
  profile: UserProfile
}

function loadOptInSession(): SavedSession | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (!raw) {
      return null
    }
    const parsed = JSON.parse(raw) as Partial<SavedSession>
    if (
      typeof parsed.token === 'string' &&
      parsed.profile &&
      typeof parsed.profile.diet === 'string' &&
      typeof parsed.profile.city === 'string' &&
      Array.isArray(parsed.profile.allergens) &&
      typeof parsed.profile.budget === 'number'
    ) {
      return { token: parsed.token, profile: parsed.profile }
    }
  } catch {
    // Ignore malformed browser storage and start fresh in memory.
  }
  return null
}

type ActiveTab = 'chat' | 'orders'

export default function App() {
  const initialSession = loadOptInSession()
  const [token, setToken] = useState<string | null>(initialSession?.token ?? null)
  const [profile, setProfile] = useState<UserProfile | null>(initialSession?.profile ?? null)
  const [activeTab, setActiveTab] = useState<ActiveTab>('chat')
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatEntry[]>([])
  const [activeConfirmationId, setActiveConfirmationId] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const [chatError, setChatError] = useState<ApiError | null>(null)

  const [cart, setCart] = useState<CartView | null>(null)
  const [cartLoading, setCartLoading] = useState(false)
  const [cartError, setCartError] = useState<ApiError | null>(null)
  const [mutatingDishId, setMutatingDishId] = useState<string | null>(null)
  const [drawerOpen, setDrawerOpen] = useState(false)

  const clearSession = useCallback(() => {
    try {
      window.localStorage.removeItem(STORAGE_KEY)
    } catch {
      // Ignore storage access restrictions.
    }
    setToken(null)
    setProfile(null)
    setConversationId(null)
    setMessages([])
    setActiveConfirmationId(null)
    setCart(null)
    setChatError(null)
    setCartError(null)
    setDrawerOpen(false)
    setActiveTab('chat')
  }, [])

  const fetchCart = useCallback(
    async (activeToken: string) => {
      setCartLoading(true)
      try {
        const view = await getCart(activeToken)
        setCart(view)
        setCartError(null)
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          clearSession()
          return
        }
        setCartError(
          err instanceof ApiError
            ? err
            : new ApiError(0, 'NETWORK_ERROR', 'Unable to refresh cart.'),
        )
      } finally {
        setCartLoading(false)
      }
    },
    [clearSession],
  )

  useEffect(() => {
    if (!token) {
      return
    }
    let cancelled = false
    getCart(token)
      .then((view) => {
        if (!cancelled) {
          setCart(view)
          setCartError(null)
        }
      })
      .catch((err: unknown) => {
        if (cancelled) {
          return
        }
        if (err instanceof ApiError && err.status === 401) {
          clearSession()
          return
        }
        setCartError(
          err instanceof ApiError
            ? err
            : new ApiError(0, 'NETWORK_ERROR', 'Unable to refresh cart.'),
        )
      })
    return () => {
      cancelled = true
    }
  }, [token, clearSession])

  useEffect(() => {
    if (!drawerOpen) {
      return
    }
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setDrawerOpen(false)
      }
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [drawerOpen])

  function handleAuthenticated(
    newToken: string,
    newProfile: UserProfile,
    rememberInLocalStorage: boolean,
  ) {
    if (rememberInLocalStorage) {
      try {
        window.localStorage.setItem(
          STORAGE_KEY,
          JSON.stringify({ token: newToken, profile: newProfile }),
        )
      } catch {
        // Fallback silently to in-memory storage if blocked.
      }
    } else {
      try {
        window.localStorage.removeItem(STORAGE_KEY)
      } catch {
        // Ignore storage access restrictions.
      }
    }
    setToken(newToken)
    setProfile(newProfile)
    setConversationId(null)
    setMessages([])
    setActiveConfirmationId(null)
    setChatError(null)
    setCartError(null)
    setActiveTab('chat')
  }

  async function handleSend(text: string) {
    if (!token || sending) {
      return
    }
    const userEntry: ChatEntry = {
      id: `u-${Date.now()}-${Math.random()}`,
      role: 'user',
      text,
    }
    setMessages((prev) => [...prev, userEntry])
    setSending(true)
    setChatError(null)
    setActiveTab('chat')

    try {
      const resp = await sendChat(token, {
        message: text,
        conversation_id: conversationId,
      })
      setConversationId(resp.conversation_id)
      setActiveConfirmationId(resp.pending_confirmation?.confirmation_id ?? null)
      const assistantEntry: ChatEntry = {
        id: `a-${Date.now()}-${Math.random()}`,
        role: 'assistant',
        text: resp.reply,
        toolTrace: resp.tool_trace,
        receipt: resp.receipt,
        usage: resp.usage,
      }
      setMessages((prev) => [...prev, assistantEntry])
      // Always re-fetch authoritative cart state after every successful turn.
      await fetchCart(token)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearSession()
        return
      }
      setChatError(
        err instanceof ApiError
          ? err
          : new ApiError(0, 'NETWORK_ERROR', 'Unable to reach the chat service.'),
      )
    } finally {
      setSending(false)
    }
  }

  async function handleUpdateQty(dishId: string, quantity: number) {
    if (!token || mutatingDishId) {
      return
    }
    setMutatingDishId(dishId)
    setCartError(null)
    try {
      const updated = await updateCartItem(token, dishId, quantity)
      setCart(updated)
      // Cart mutation invalidates prior checkout previews.
      setActiveConfirmationId(null)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearSession()
        return
      }
      setCartError(
        err instanceof ApiError
          ? err
          : new ApiError(0, 'NETWORK_ERROR', 'Unable to update cart item.'),
      )
    } finally {
      setMutatingDishId(null)
    }
  }

  async function handleRemoveItem(dishId: string) {
    if (!token || mutatingDishId) {
      return
    }
    setMutatingDishId(dishId)
    setCartError(null)
    try {
      const updated = await removeCartItem(token, dishId)
      setCart(updated)
      setActiveConfirmationId(null)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearSession()
        return
      }
      setCartError(
        err instanceof ApiError
          ? err
          : new ApiError(0, 'NETWORK_ERROR', 'Unable to remove cart item.'),
      )
    } finally {
      setMutatingDishId(null)
    }
  }

  if (!token || !profile) {
    return <OnboardingView onAuthenticated={handleAuthenticated} />
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            <svg width="19" height="19" viewBox="0 0 24 24" fill="none">
              <path
                d="M4 13h16a8 8 0 0 1-16 0Zm4-3c0-1.5 1-2 1-3.5M12 10c0-1.5 1-2 1-3.5M16 10c0-1.5 1-2 1-3.5"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </svg>
          </div>
          <div>
            <span className="brand-name">Twiggy Genie</span>
            <span className="brand-sub">SafeCart · MCP ordering</span>
          </div>
        </div>

        <div className="profile-strip" aria-label="Active profile constraints">
          <span className="pill">{profile.city}</span>
          <span className="pill pill-diet">{profile.diet}</span>
          <span className="pill pill-allergen">
            {profile.allergens.length > 0
              ? `Allergens: ${profile.allergens.join(', ')}`
              : 'No allergens declared'}
          </span>
          <span className="pill">Budget: {formatInr(profile.budget)}</span>
        </div>

        <div className="topbar-actions">
          <nav className="nav-tabs" aria-label="Primary views">
            <button
              type="button"
              className={`nav-tab${activeTab === 'chat' ? ' active' : ''}`}
              aria-current={activeTab === 'chat' ? 'page' : undefined}
              onClick={() => setActiveTab('chat')}
            >
              Order
            </button>
            <button
              type="button"
              className={`nav-tab${activeTab === 'orders' ? ' active' : ''}`}
              aria-current={activeTab === 'orders' ? 'page' : undefined}
              onClick={() => setActiveTab('orders')}
            >
              Orders
            </button>
          </nav>
          <button type="button" className="btn btn-ghost btn-sm" onClick={clearSession}>
            New session
          </button>
        </div>
      </header>

      {activeTab === 'chat' ? (
        <>
          <main className="workspace">
            <ChatPanel
              profile={profile}
              messages={messages}
              sending={sending}
              error={chatError}
              activeConfirmationId={activeConfirmationId}
              onSend={(msg) => void handleSend(msg)}
              onDismissError={() => setChatError(null)}
            />
            <CartPanel
              cart={cart}
              loading={cartLoading}
              mutatingDishId={mutatingDishId}
              error={cartError}
              chatBusy={sending}
              drawerOpen={drawerOpen}
              onCloseDrawer={() => setDrawerOpen(false)}
              onUpdateQty={(id, qty) => void handleUpdateQty(id, qty)}
              onRemoveItem={(id) => void handleRemoveItem(id)}
              onRequestPreview={() => void handleSend('Preview my order.')}
            />
          </main>
          <button
            type="button"
            className="mobile-cart-toggle"
            aria-expanded={drawerOpen}
            onClick={() => setDrawerOpen(true)}
          >
            <span>Cart · {cart?.item_count ?? 0} item(s)</span>
            <span>{cart ? formatInr(cart.subtotal_inr) : '₹0'}</span>
          </button>
        </>
      ) : (
        <OrdersView token={token} onUnauthorized={clearSession} />
      )}
    </div>
  )
}
