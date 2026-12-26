import { useCallback, useEffect, useState } from 'react'
import {
  ApiError,
  formatInr,
  getCart,
  getMe,
  listOrders,
  logout,
  removeCartItem,
  sendChat,
  updateCartItem,
  type AuthSessionResponse,
  type CartView,
  type ProfileResponse,
  type UserAccountResponse,
  type UserProfile,
} from './api'
import { AuthModal, type AuthTab } from './components/AuthModal'
import { CartPanel } from './components/CartPanel'
import { ChatPanel, type ChatEntry } from './components/ChatPanel'
import { OnboardingView } from './components/OnboardingView'
import { OrdersView } from './components/OrdersView'
import { ProfileEditor } from './components/ProfileEditor'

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

function saveOptInSession(token: string, profile: UserProfile) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ token, profile }))
  } catch {
    // Fallback silently to in-memory storage if blocked.
  }
}

function removeOptInSession() {
  try {
    window.localStorage.removeItem(STORAGE_KEY)
  } catch {
    // Ignore storage access restrictions.
  }
}

function toUserProfile(profile: ProfileResponse): UserProfile {
  return {
    diet: profile.diet,
    allergens: profile.allergens,
    city: profile.city,
    budget: profile.budget,
  }
}

type ActiveTab = 'chat' | 'orders'

export default function App() {
  const initialSession = loadOptInSession()
  const [token, setToken] = useState<string | null>(initialSession?.token ?? null)
  const [profile, setProfile] = useState<UserProfile | null>(initialSession?.profile ?? null)
  const [account, setAccount] = useState<UserAccountResponse | null>(null)
  const [rememberSession, setRememberSession] = useState<boolean>(initialSession !== null)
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

  const [authModalOpen, setAuthModalOpen] = useState(false)
  const [authModalTab, setAuthModalTab] = useState<AuthTab>('login')
  const [authModalKey, setAuthModalKey] = useState(0)
  const [authNotice, setAuthNotice] = useState<string | null>(null)

  const [profileModalOpen, setProfileModalOpen] = useState(false)
  const [profileModalKey, setProfileModalKey] = useState(0)
  const [loggingOut, setLoggingOut] = useState(false)

  const clearSession = useCallback((notice?: string) => {
    removeOptInSession()
    setToken(null)
    setProfile(null)
    setAccount(null)
    setRememberSession(false)
    setConversationId(null)
    setMessages([])
    setActiveConfirmationId(null)
    setCart(null)
    setChatError(null)
    setCartError(null)
    setDrawerOpen(false)
    setProfileModalOpen(false)
    setActiveTab('chat')
    setAuthNotice(notice ?? null)
  }, [])

  const handleUnauthorized = useCallback(() => {
    clearSession('Your session expired or was revoked. Please sign in again.')
    setAuthModalTab('login')
    setAuthModalKey((k) => k + 1)
    setAuthModalOpen(true)
  }, [clearSession])

  const openAuthModal = useCallback((tab: AuthTab) => {
    setAuthModalTab(tab)
    setAuthModalKey((k) => k + 1)
    setAuthModalOpen(true)
  }, [])

  const openProfileModal = useCallback(() => {
    setProfileModalKey((k) => k + 1)
    setProfileModalOpen(true)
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
          handleUnauthorized()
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
    [handleUnauthorized],
  )

  useEffect(() => {
    if (!token) {
      return
    }
    let cancelled = false
    Promise.all([getMe(token), getCart(token), listOrders(token)])
      .then(([me, view]) => {
        if (cancelled) {
          return
        }
        setAccount(me)
        setProfile(toUserProfile(me.profile))
        setCart(view)
        setCartError(null)
      })
      .catch((err: unknown) => {
        if (cancelled) {
          return
        }
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized()
          return
        }
        setCartError(
          err instanceof ApiError
            ? err
            : new ApiError(0, 'NETWORK_ERROR', 'Unable to refresh session data.'),
        )
      })
    return () => {
      cancelled = true
    }
  }, [token, handleUnauthorized])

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
      saveOptInSession(newToken, newProfile)
    } else {
      removeOptInSession()
    }
    setRememberSession(rememberInLocalStorage)
    setToken(newToken)
    setProfile(newProfile)
    setAccount(null)
    setConversationId(null)
    setMessages([])
    setActiveConfirmationId(null)
    setChatError(null)
    setCartError(null)
    setAuthNotice(null)
    setActiveTab('chat')
  }

  function handleAccountAuthSuccess(session: AuthSessionResponse, rememberMe: boolean) {
    const nextProfile = toUserProfile(session.user.profile)
    if (rememberMe) {
      saveOptInSession(session.token, nextProfile)
    } else {
      removeOptInSession()
    }
    setRememberSession(rememberMe)
    setToken(session.token)
    setProfile(nextProfile)
    setAccount(session.user)
    setConversationId(null)
    setMessages([])
    setActiveConfirmationId(null)
    setChatError(null)
    setCartError(null)
    setAuthNotice(null)
    setAuthModalOpen(false)
    setActiveTab('chat')
  }

  function handleProfileSaved(updated: ProfileResponse) {
    const nextProfile = toUserProfile(updated)
    setProfile(nextProfile)
    setAccount((prev) => (prev ? { ...prev, profile: updated } : prev))
    if (rememberSession && token) {
      saveOptInSession(token, nextProfile)
    }
    // Backend bumps profile_version on any change, invalidating pending previews.
    setActiveConfirmationId(null)
  }

  async function handleLogout() {
    if (!token || loggingOut) {
      return
    }
    setLoggingOut(true)
    try {
      await logout(token)
    } catch {
      // Clear local session regardless so user is never trapped signed in.
    } finally {
      setLoggingOut(false)
      clearSession()
    }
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
        handleUnauthorized()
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
        handleUnauthorized()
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
        handleUnauthorized()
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

  const isRegisteredAccount = account !== null && !account.is_eval && Boolean(account.email)
  const accountLabel = account?.display_name || account?.email || 'Profile'

  if (!token || !profile) {
    return (
      <>
        <OnboardingView
          onAuthenticated={handleAuthenticated}
          onOpenAuth={openAuthModal}
          authNotice={authNotice}
        />
        <AuthModal
          key={authModalKey}
          open={authModalOpen}
          initialTab={authModalTab}
          notice={authNotice}
          onClose={() => setAuthModalOpen(false)}
          onSuccess={handleAccountAuthSuccess}
        />
      </>
    )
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

          <button type="button" className="btn btn-secondary btn-sm" onClick={openProfileModal}>
            {isRegisteredAccount ? accountLabel : 'Profile'}
          </button>

          {isRegisteredAccount ? (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              disabled={loggingOut}
              onClick={() => void handleLogout()}
            >
              {loggingOut ? 'Signing out…' : 'Sign out'}
            </button>
          ) : (
            <>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => openAuthModal('login')}
              >
                Sign in
              </button>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => clearSession()}>
                New session
              </button>
            </>
          )}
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
        <OrdersView token={token} onUnauthorized={handleUnauthorized} />
      )}

      <AuthModal
        key={authModalKey}
        open={authModalOpen}
        initialTab={authModalTab}
        notice={authNotice}
        onClose={() => setAuthModalOpen(false)}
        onSuccess={handleAccountAuthSuccess}
      />

      <ProfileEditor
        key={profileModalKey}
        open={profileModalOpen}
        token={token}
        profile={profile}
        profileVersion={account?.profile.version ?? null}
        hasPendingConfirmation={activeConfirmationId !== null}
        onClose={() => setProfileModalOpen(false)}
        onSaved={handleProfileSaved}
        onUnauthorized={handleUnauthorized}
      />
    </div>
  )
}
