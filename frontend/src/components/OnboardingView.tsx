import { useState, type FormEvent } from 'react'
import {
  ApiError,
  CANONICAL_CITIES,
  createEvalToken,
  type DietType,
  type UserProfile,
} from '../api'
import { ConstraintFields, MAX_BUDGET_INR } from './ConstraintFields'

interface OnboardingViewProps {
  onAuthenticated: (token: string, profile: UserProfile, rememberInLocalStorage: boolean) => void
  onOpenAuth: (tab: 'login' | 'signup') => void
  authNotice?: string | null
}

export function OnboardingView({ onAuthenticated, onOpenAuth, authNotice }: OnboardingViewProps) {
  const [diet, setDiet] = useState<DietType>('veg')
  const [selectedAllergens, setSelectedAllergens] = useState<string[]>([])
  const [city, setCity] = useState<string>(CANONICAL_CITIES[0])
  const [budgetInput, setBudgetInput] = useState('500')
  const [rememberToken, setRememberToken] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)

    const parsedBudget = Number(budgetInput)
    if (!Number.isInteger(parsedBudget) || parsedBudget < 0 || parsedBudget > MAX_BUDGET_INR) {
      setError(
        new ApiError(
          422,
          'INVALID_BUDGET',
          'Budget must be a whole number between 0 and 21,474,836 INR.',
        ),
      )
      return
    }

    setSubmitting(true)
    try {
      const profile: UserProfile = {
        diet,
        allergens: selectedAllergens,
        city,
        budget: parsedBudget,
      }
      const { token } = await createEvalToken(profile)
      onAuthenticated(token, profile, rememberToken)
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err)
      } else {
        setError(new ApiError(0, 'NETWORK_ERROR', 'Unable to reach the Twiggy Genie backend.'))
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="onboarding-page">
      <section className="onboarding-card" aria-labelledby="onboarding-title">
        <div className="onboarding-header onboarding-header-split">
          <div className="onboarding-brand-row">
            <div className="brand-mark" aria-hidden="true">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
                <path
                  d="M4 13h16a8 8 0 0 1-16 0Zm4-3c0-1.5 1-2 1-3.5M12 10c0-1.5 1-2 1-3.5M16 10c0-1.5 1-2 1-3.5"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            </div>
            <div>
              <h1 id="onboarding-title">Twiggy Genie</h1>
              <p>Set your dietary rules, allergens, city, and budget to start a SafeCart session.</p>
            </div>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => onOpenAuth('login')}
          >
            Sign in
          </button>
        </div>

        {authNotice ? (
          <div className="alert alert-warning" role="status">
            {authNotice}
          </div>
        ) : null}

        <form onSubmit={handleSubmit}>
          <ConstraintFields
            idPrefix="onboarding"
            diet={diet}
            allergens={selectedAllergens}
            city={city}
            budgetInput={budgetInput}
            minBudget={0}
            onDietChange={setDiet}
            onAllergensChange={setSelectedAllergens}
            onCityChange={setCity}
            onBudgetInputChange={setBudgetInput}
          />

          <label className="persist-check">
            <input
              type="checkbox"
              checked={rememberToken}
              onChange={(e) => setRememberToken(e.target.checked)}
            />
            <span>
              Remember this session in browser <code>localStorage</code> across reloads. Unchecked
              (default): token stays strictly in memory only.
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

          <div className="form-section">
            <button
              type="submit"
              className="btn btn-primary"
              style={{ width: '100%' }}
              disabled={submitting}
            >
              {submitting ? 'Starting session…' : 'Start ordering session'}
            </button>
          </div>
        </form>

        <p className="onboarding-auth-footer">
          Want to save your profile?{' '}
          <button
            type="button"
            className="inline-link-btn"
            onClick={() => onOpenAuth('signup')}
          >
            Create an account
          </button>{' '}
          or{' '}
          <button
            type="button"
            className="inline-link-btn"
            onClick={() => onOpenAuth('login')}
          >
            sign in
          </button>
          .
        </p>
      </section>
    </main>
  )
}
