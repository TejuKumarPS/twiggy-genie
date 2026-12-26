import { useEffect, useState, type FormEvent } from 'react'
import {
  ApiError,
  updateProfile,
  type DietType,
  type ProfileResponse,
  type UserProfile,
} from '../api'
import { ConstraintFields, MAX_BUDGET_INR } from './ConstraintFields'

interface ProfileEditorProps {
  open: boolean
  token: string
  profile: UserProfile
  profileVersion?: number | null
  hasPendingConfirmation: boolean
  onClose: () => void
  onSaved: (updated: ProfileResponse) => void
  onUnauthorized: () => void
}

export function ProfileEditor({
  open,
  token,
  profile,
  profileVersion,
  hasPendingConfirmation,
  onClose,
  onSaved,
  onUnauthorized,
}: ProfileEditorProps) {
  const [diet, setDiet] = useState<DietType>(profile.diet)
  const [allergens, setAllergens] = useState<string[]>(profile.allergens)
  const [city, setCity] = useState<string>(profile.city)
  const [budgetInput, setBudgetInput] = useState(String(profile.budget))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [savedVersion, setSavedVersion] = useState<number | null>(null)

  useEffect(() => {
    if (!open) {
      return
    }
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !saving) {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [open, saving, onClose])

  if (!open) {
    return null
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)
    setSavedVersion(null)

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

    setSaving(true)
    try {
      const updated = await updateProfile(token, {
        diet,
        allergens,
        city,
        budget: parsedBudget,
      })
      setSavedVersion(updated.version)
      onSaved(updated)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized()
        return
      }
      setError(
        err instanceof ApiError
          ? err
          : new ApiError(0, 'NETWORK_ERROR', 'Unable to update your profile.'),
      )
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget && !saving) {
          onClose()
        }
      }}
    >
      <div
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="profile-modal-title"
      >
        <div className="modal-header">
          <div>
            <h2 id="profile-modal-title">Edit SafeCart profile</h2>
            <p className="modal-subtitle">
              Current version: <strong>v{savedVersion ?? profileVersion ?? 1}</strong>
            </p>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-label="Close profile editor"
            disabled={saving}
            onClick={onClose}
          >
            ✕
          </button>
        </div>

        <div className="alert alert-warning" role="note">
          <strong>Heads up:</strong> Changing any preference increments your profile version and
          invalidates any pending checkout preview.
          {hasPendingConfirmation ? ' Your active order preview will need to be generated again.' : ''}
        </div>

        <form onSubmit={handleSubmit} noValidate>
          <ConstraintFields
            idPrefix="profile"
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

          {savedVersion !== null ? (
            <div className="alert alert-success" role="status">
              <strong>Profile saved (v{savedVersion}).</strong> Any previous order preview has been
              invalidated when preferences changed.
            </div>
          ) : null}

          {error ? (
            <div className="alert alert-error" role="alert">
              <strong>{error.message}</strong>
              <div className="reason-list">
                <span className="code-chip">{error.code}</span>
              </div>
            </div>
          ) : null}

          <div className="form-section modal-actions">
            <button type="button" className="btn btn-secondary" disabled={saving} onClick={onClose}>
              Close
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? 'Saving…' : 'Save changes'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
