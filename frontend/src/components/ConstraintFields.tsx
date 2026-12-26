import { useState } from 'react'
import {
  CANONICAL_ALLERGENS,
  CANONICAL_CITIES,
  DIET_OPTIONS,
  type DietType,
} from '../api'

export const MAX_BUDGET_INR = 21474836

function formatAllergenLabel(tag: string): string {
  return tag.replace('_', ' ')
}

interface ConstraintFieldsProps {
  idPrefix: string
  diet: DietType
  allergens: string[]
  city: string
  budgetInput: string
  minBudget: number
  onDietChange: (diet: DietType) => void
  onAllergensChange: (allergens: string[]) => void
  onCityChange: (city: string) => void
  onBudgetInputChange: (value: string) => void
}

export function ConstraintFields({
  idPrefix,
  diet,
  allergens,
  city,
  budgetInput,
  minBudget,
  onDietChange,
  onAllergensChange,
  onCityChange,
  onBudgetInputChange,
}: ConstraintFieldsProps) {
  const [customAllergen, setCustomAllergen] = useState('')
  const customTags = allergens.filter((tag) => !CANONICAL_ALLERGENS.includes(tag))
  const dietLabelId = `${idPrefix}-diet-label`
  const cityId = `${idPrefix}-city-select`
  const budgetId = `${idPrefix}-budget-input`

  function toggleAllergen(tag: string) {
    onAllergensChange(
      allergens.includes(tag) ? allergens.filter((item) => item !== tag) : [...allergens, tag],
    )
  }

  function addCustomAllergen() {
    const cleaned = customAllergen.trim().toLowerCase()
    if (!cleaned) {
      return
    }
    if (!allergens.includes(cleaned)) {
      onAllergensChange([...allergens, cleaned])
    }
    setCustomAllergen('')
  }

  return (
    <>
      <div className="form-section">
        <span className="form-label" id={dietLabelId}>
          Dietary preference
        </span>
        <div className="diet-grid" role="group" aria-labelledby={dietLabelId}>
          {DIET_OPTIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              className={`choice-btn${diet === option.value ? ' selected' : ''}`}
              aria-pressed={diet === option.value}
              onClick={() => onDietChange(option.value)}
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
            const checked = allergens.includes(tag)
            return (
              <label key={tag} className={`allergen-chip${checked ? ' selected' : ''}`}>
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
          <button type="button" className="btn btn-secondary" onClick={addCustomAllergen}>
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
          Custom allergens outside the 7 catalogue tags are preserved conservatively and flagged as
          unverifiable rather than assumed safe.
        </p>
      </div>

      <div className="form-section two-col">
        <div>
          <label className="form-label" htmlFor={cityId}>
            Delivery city
          </label>
          <select
            id={cityId}
            className="select-input"
            value={city}
            onChange={(e) => onCityChange(e.target.value)}
          >
            {CANONICAL_CITIES.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="form-label" htmlFor={budgetId}>
            Saved budget (INR)
          </label>
          <input
            id={budgetId}
            type="number"
            className="text-input"
            min={minBudget}
            max={MAX_BUDGET_INR}
            step={1}
            value={budgetInput}
            onChange={(e) => onBudgetInputChange(e.target.value)}
          />
        </div>
      </div>
    </>
  )
}
