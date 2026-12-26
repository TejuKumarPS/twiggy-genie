import { useEffect, useState, type FormEvent } from 'react'
import {
  ApiError,
  CANONICAL_CITIES,
  login,
  signup,
  type AuthSessionResponse,
  type DietType,
} from '../api'
import { ConstraintFields, MAX_BUDGET_INR } from './ConstraintFields'

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

export type AuthTab = 'login' | 'signup'

interface AuthModalProps {
  open: boolean
  initialTab: AuthTab
  notice?: string | null
  onClose: () => void
  onSuccess: (session: AuthSessionResponse, rememberMe: boolean) => void
}

export function AuthModal({
  open,
  initialTab,
  notice,
  onClose,
  onSuccess,
}: AuthModalProps) {
  const [tab, setTab] = useState<AuthTab>(initialTab)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [diet, setDiet] = useState<DietType>('veg')
  const [allergens, setAllergens] = useState<string[]>([])
  const [city, setCity] = useState<string>(CANONICAL_CITIES[0])
  const [budgetInput, setBudgetInput] = useState('500')
  const [rememberMe, setRememberMe] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)

  useEffect(() => {
    if (!open) {
      return
    }
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !submitting) {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [open, submitting, onClose])

  if (!open) {
    return null
  }

  function switchTab(next: AuthTab) {
    setTab(next)
    setError(null)
  }

  function handleClose() {
    setPassword('')
    setError(null)
    onClose()
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)

    const normalizedEmail = email.trim().toLowerCase()
    if (!EMAIL_RE.test(normalizedEmail)) {
      setError(new ApiError(422, 'INVALID_EMAIL', 'Please enter a valid email address.'))
      return
    }

    if (tab === 'login') {
      if (!password) {
        setError(new ApiError(422, 'INVALID_PASSWORD', 'Please enter your password.'))
        return
      }
      setSubmitting(true)
      try {
        const session = await login({ email: normalizedEmail, password })
        setPassword('')
        onSuccess(session, rememberMe)
      } catch (err) {
        setError(
          err instanceof ApiError
            ? err
            : new ApiError(0, 'NETWORK_ERROR', 'Unable to reach the authentication service.'),
        )
      } finally {
        setSubmitting(false)
      }
      return
    }

    if (password.length < 8) {
      setError(
        new ApiError(422, 'INVALID_PASSWORD', 'Password must be at least 8 characters long.'),
      )
      return
    }

    const parsedBudget = Number(budgetInput)
    if (!Number.isInteger(parsedBudget) || parsedBudget < 1 || parsedBudget > MAX_BUDGET_INR) {
      setError(
        new ApiError(
          422,
          'INVALID_BUDGET',
          'Budget must be a whole number between 1 and 21,474,836 INR.',
        ),
      )
      return
    }

    setSubmitting(true)
    try {
      const cleanedName = displayName.trim()
      const session = await signup({
        email: normalizedEmail,
        password,
        display_name: cleanedName || null,
        diet,
        allergens,
        city,
        budget: parsedBudget,
      })
      setPassword('')
      onSuccess(session, rememberMe)
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err
          : new ApiError(0, 'NETWORK_ERROR', 'Unable to reach the authentication service.'),
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget && !submitting) {
          handleClose()
        }
      }}
    >
      <div
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-modal-title"
      >
        <div className="modal-header">
          <div>
            <h2 id="auth-modal-title">{tab === 'login' ? 'Sign in to Twiggy Genie' : 'Create an account'}</h2>
            <p className="modal-subtitle">
              {tab === 'login'
                ? 'Access your saved dietary rules, cart, and order history.'
                : 'Save your SafeCart profile across sessions with Argon2-protected sign in.'}
            </p>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-label="Close authentication modal"
            disabled={submitting}
            onClick={handleClose}
          >
            ✕
          </button>
        </div>

        <div className="nav-tabs modal-tabs" role="tablist" aria-label="Authentication mode">
          <button
            type="button"
            role="tab"
            className={`nav-tab${tab === 'login' ? ' active' : ''}`}
            aria-selected={tab === 'login'}
            onClick={() => switchTab('login')}
          >
            Login
          </button>
          <button
            type="button"
            role="tab"
            className={`nav-tab${tab === 'signup' ? ' active' : ''}`}
            aria-selected={tab === 'signup'}
            onClick={() => switchTab('signup')}
          >
            Sign up
          </button>
        </div>

        {notice ? (
          <div className="alert alert-warning" role="status">
            {notice}
          </div>
        ) : null}

        <form onSubmit={handleSubmit} noValidate>
          <div className="form-section">
            <label className="form-label" htmlFor="auth-email">
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              className="text-input"
              autoComplete="email"
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <div className="form-section">
            <label className="form-label" htmlFor="auth-password">
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              className="text-input"
              autoComplete={tab === 'login' ? 'current-password' : 'new-password'}
              placeholder={tab === 'login' ? 'Your password' : 'Minimum 8 characters'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          {tab === 'signup' ? (
            <>
              <div className="form-section">
                <label className="form-label" htmlFor="auth-display-name">
                  Display name (optional)
                </label>
                <input
                  id="auth-display-name"
                  type="text"
                  className="text-input"
                  autoComplete="name"
                  maxLength={120}
                  placeholder="How should Genie greet you?"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                />
              </div>

              <ConstraintFields
                idPrefix="signup"
                diet={diet}
                allergens={allergens}
                city={city}
                budgetInput={budgetInput}
                minBudget={1}
                onDietChange={setDiet}
                onAllergensChange={setAllergens}
                onCityChange={setCity}
                onBudgetInputChange={setBudgetInput}
              />
            </>
          ) : null}

          <label className="persist-check">
            <input
              type="checkbox"
              checked={rememberMe}
              onChange={(e) => setRememberMe(e.target.checked)}
            />
            <span>
              Remember me in browser <code>localStorage</code>. Unchecked (default): session token
              stays in memory only.
            </span>
          </label>

          {error ? (
            <div className="alert alert-error" role="alert">
              <strong>{error.message}</strong>
              <div className="reason-list">
                <span className="code-chip">{error.code}</span>
              </div>
            </div>
          ) : null}

          <div className="form-section modal-actions">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={submitting}
              onClick={handleClose}
            >
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting
                ? tab === 'login'
                  ? 'Signing in…'
                  : 'Creating account…'
                : tab === 'login'
                  ? 'Sign in'
                  : 'Create account'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
