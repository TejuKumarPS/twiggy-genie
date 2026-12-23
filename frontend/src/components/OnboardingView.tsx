import { useState, type FormEvent } from 'react'
import {
  ApiError,
  CANONICAL_ALLERGENS,
  CANONICAL_CITIES,
  DIET_OPTIONS,
  createEvalToken,
  type DietType,
  type UserProfile,
} from '../api'

interface OnboardingViewProps {
  onAuthenticated: (token: string, profile: UserProfile, rememberInLocalStorage: boolean) => void
}

function formatAllergenLabel(tag: string): string {
  return tag.replace('_', ' ')
}

export function OnboardingView({ onAuthenticated }: OnboardingViewProps) {
  const [diet, setDiet] = useState<DietType>('veg')
  const [selectedAllergens, setSelectedAllergens] = useState<string[]>([])
  const [customAllergen, setCustomAllergen] = useState('')
  const [city, setCity] = useState<string>(CANONICAL_CITIES[0])
  const [budgetInput, setBudgetInput] = useState('500')
  const [rememberToken, setRememberToken] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)

  const customTags = selectedAllergens.filter((tag) => !CANONICAL_ALLERGENS.includes(tag))

  function toggleAllergen(tag: string) {
    setSelectedAllergens((prev) =>
      prev.includes(tag) ? prev.filter((item) => item !== tag) : [...prev, tag],
    )
  }

  function addCustomAllergen() {
    const cleaned = customAllergen.trim().toLowerCase()
    if (!cleaned) {
      return
    }
    setSelectedAllergens((prev) => (prev.includes(cleaned) ? prev : [...prev, cleaned]))
    setCustomAllergen('')
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)

    const parsedBudget = Number(budgetInput)
    if (!Number.isInteger(parsedBudget) || parsedBudget < 0 || parsedBudget > 21474836) {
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
        <div className="onboarding-header">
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

        <form onSubmit={handleSubmit}>
          <div className="form-section">
            <span className="form-label" id="diet-label">
              Dietary preference
            </span>
            <div className="diet-grid" role="group" aria-labelledby="diet-label">
              {DIET_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  className={`choice-btn${diet === option.value ? ' selected' : ''}`}
                  aria-pressed={diet === option.value}
                  onClick={() => setDiet(option.value)}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>

          <div className="form-section">
            <span className="form-label">Declared allergens</span>
            <div className="allergen-grid">
              {CANONICAL_ALLERGENS.map((tag) => {
                const checked = selectedAllergens.includes(tag)
                return (
                  <label
                    key={tag}
                    className={`allergen-chip${checked ? ' selected' : ''}`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleAllergen(tag)}
                    />
                    {formatAllergenLabel(tag)}
                  </label>
                )
              })}
            </div>

            <div className="inline-row">
              <input
                type="text"
                className="text-input"
                placeholder="Add custom allergen (e.g. sesame, mustard)"
                value={customAllergen}
                onChange={(e) => setCustomAllergen(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault()
                    addCustomAllergen()
                  }
                }}
              />
              <button
                type="button"
                className="btn btn-secondary"
                onClick={addCustomAllergen}
              >
                Add
              </button>
            </div>
            {customTags.length > 0 ? (
              <div className="custom-tags">
                {customTags.map((tag) => (
                  <span key={tag} className="pill pill-allergen">
                    {tag}
                    <button
                      type="button"
                      className="tag-remove"
                      aria-label={`Remove ${tag}`}
                      onClick={() => toggleAllergen(tag)}
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
            ) : null}
            <p className="form-hint">
              Custom allergens outside the 7 catalogue tags are preserved conservatively and flagged
              as unverifiable rather than assumed safe.
            </p>
          </div>

          <div className="form-section two-col">
            <div>
              <label className="form-label" htmlFor="city-select">
                Delivery city
              </label>
              <select
                id="city-select"
                className="select-input"
                value={city}
                onChange={(e) => setCity(e.target.value)}
              >
                {CANONICAL_CITIES.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="form-label" htmlFor="budget-input">
                Saved budget (INR)
              </label>
              <input
                id="budget-input"
                type="number"
                className="text-input"
                min={0}
                max={21474836}
                step={1}
                value={budgetInput}
                onChange={(e) => setBudgetInput(e.target.value)}
              />
            </div>
          </div>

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
            <button type="submit" className="btn btn-primary" style={{ width: '100%' }} disabled={submitting}>
              {submitting ? 'Starting session…' : 'Start ordering session'}
            </button>
          </div>
        </form>
      </section>
    </main>
  )
}
