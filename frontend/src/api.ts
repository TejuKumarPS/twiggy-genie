export type DietType = 'veg' | 'jain' | 'eggetarian' | 'nonveg'

export const DIET_OPTIONS: readonly { value: DietType; label: string }[] = [
  { value: 'veg', label: 'Veg' },
  { value: 'jain', label: 'Jain' },
  { value: 'eggetarian', label: 'Eggetarian' },
  { value: 'nonveg', label: 'Non-veg' },
]

export const CANONICAL_ALLERGENS: readonly string[] = [
  'dairy',
  'egg',
  'gluten',
  'peanut',
  'shellfish',
  'soy',
  'tree_nut',
]

export const CANONICAL_CITIES: readonly string[] = [
  'Bengaluru',
  'Chennai',
  'Delhi',
  'Hyderabad',
  'Mumbai',
  'Pune',
]

export interface UserProfile {
  diet: DietType
  allergens: string[]
  city: string
  budget: number
}

export interface ProfileResponse {
  diet: DietType
  allergens: string[]
  city: string
  address: string
  lat: number
  lng: number
  budget: number
  currency: 'INR'
  version: number
}

export interface UserAccountResponse {
  id: string
  email: string | null
  display_name: string | null
  is_eval: boolean
  profile: ProfileResponse
}

export interface AuthSessionResponse {
  token: string
  user: UserAccountResponse
}

export interface SignupRequest {
  email: string
  password: string
  display_name?: string | null
  diet: DietType
  allergens: string[]
  city: string
  budget: number
}

export interface LoginRequest {
  email: string
  password: string
}

export interface ProfileUpdateRequest {
  diet?: DietType
  allergens?: string[]
  city?: string
  budget?: number
}

export interface EvalTokenRequest {
  diet: DietType
  allergens: string[]
  city: string
  budget: number
}

export interface EvalTokenResponse {
  token: string
}

export interface RestaurantSummary {
  id: string
  name: string
  city: string
  cuisine: string
  rating: number
  open_hours: string
  is_open: boolean
  orderable: boolean
  price_band: number
  distance_km: number
  travel_minutes: number
  eta_minutes: number
}

export interface SearchRestaurantsResponse {
  city: string
  restaurants: RestaurantSummary[]
  total: number
}

export interface DishEligibilityResult {
  eligible: boolean
  reason_codes: string[]
  declared_allergen_conflicts: string[]
  unverifiable_allergens: string[]
  allergen_note: string | null
}

export interface MenuDishItem {
  id: string
  restaurant_id: string
  name: string
  veg_type: string
  jain_friendly: boolean
  spice_level: number
  allergens: string[]
  price: number | string
  currency: 'INR'
  prep_minutes: number
  eta_minutes: number
  rating: number
  eligibility: DishEligibilityResult
}

export interface MenuResponse {
  restaurant: Omit<RestaurantSummary, 'eta_minutes'>
  dishes: MenuDishItem[]
  total_dishes: number
}

export interface CartRestaurantInfo {
  id: string
  name: string
  city: string
  is_open: boolean
}

export interface CartItemView {
  dish_id: string
  name: string
  quantity: number
  unit_price_paise: number
  line_total_paise: number
  unit_price: number | string
  line_total: number | string
  currency: 'INR'
  prep_minutes: number
  spice_level: number
  veg_type: string
  jain_friendly: boolean
  allergens: string[]
}

export interface CartView {
  cart_id: string | null
  version: number
  restaurant: CartRestaurantInfo | null
  items: CartItemView[]
  item_count: number
  line_count: number
  subtotal_paise: number
  subtotal_inr: number | string
  currency: 'INR'
  travel_minutes: number | null
  eta_minutes: number | null
}

export interface SnapshotLineItem {
  dish_id: string
  name: string
  quantity: number
  unit_price_paise: number
  line_total_paise: number
  unit_price: number | string
  line_total: number | string
  currency: 'INR'
}

export interface OrderPreviewResponse {
  confirmation_id: string
  expires_at: string
  cart_version: number
  profile_version: number
  restaurant: CartRestaurantInfo
  items: SnapshotLineItem[]
  subtotal_paise: number
  subtotal_inr: number | string
  currency: 'INR'
  eta_minutes: number
  required_acknowledgements: string[]
  acknowledged: string[]
  missing_acknowledgements: string[]
  orderable: boolean
}

export interface OrderResponse {
  id: string
  confirmation_id: string
  restaurant_id: string
  status: string
  placed_at: string
  eta_minutes: number
  items: SnapshotLineItem[]
  subtotal_paise: number
  total_paise: number
  subtotal_inr: number | string
  total_inr: number | string
  currency: 'INR'
}

export interface OrderEventItem {
  id: string
  old_status: string | null
  new_status: string
  occurred_at: string
}

export interface OrderTrackingResponse {
  id: string
  status: string
  placed_at: string
  eta_minutes: number
  items: SnapshotLineItem[]
  subtotal_paise: number
  total_paise: number
  subtotal_inr: number | string
  total_inr: number | string
  currency: 'INR'
  restaurant: CartRestaurantInfo
  next_status: string | null
  estimated_minutes_to_next: number | null
  events: OrderEventItem[]
}

export interface OrderSummaryItem {
  id: string
  restaurant_id: string
  restaurant_name: string
  status: string
  placed_at: string
  eta_minutes: number
  item_count: number
  subtotal_paise: number
  total_paise: number
  subtotal_inr: number | string
  total_inr: number | string
  currency: 'INR'
}

export interface OrderListResponse {
  orders: OrderSummaryItem[]
  total: number
}

export interface ToolTraceEntry {
  tool_name: string
  arguments: Record<string, unknown>
  summary: string
  outcome: 'ok' | 'error' | 'blocked'
  error_code: string | null
  duration_ms: number
}

export interface PendingConfirmationSummary {
  confirmation_id: string
  expires_at: string
  required_acknowledgements: string[]
  missing_acknowledgements: string[]
  orderable: boolean
}

export interface ConstraintReceiptItem {
  dish_id: string
  name: string
  quantity: number
  unit_price: number | string
  line_total: number | string
  currency: 'INR'
}

export interface ConstraintReceipt {
  confirmation_id: string
  restaurant_id: string
  restaurant_name: string
  city: string
  items: ConstraintReceiptItem[]
  subtotal: number | string
  currency: 'INR'
  eta_minutes: number
  diet_policy: string
  declared_allergens: string[]
  allergen_disclaimer: string
  required_acknowledgements: string[]
  missing_acknowledgements: string[]
  expires_at: string
  orderable: boolean
}

export interface AgentUsage {
  model: string
  rounds: number
  tool_calls: number
  total_latency_ms: number
  model_latency_ms: number
  prompt_tokens: number | null
  completion_tokens: number | null
  total_tokens: number | null
}

export interface ChatRequest {
  message: string
  conversation_id?: string | null
}

export interface ChatResponse {
  conversation_id: string
  reply: string
  tool_trace: ToolTraceEntry[]
  pending_confirmation: PendingConfirmationSummary | null
  receipt: ConstraintReceipt | null
  usage: AgentUsage | null
  prompt_version: string
}

interface StructuredErrorDetail {
  code?: string
  message?: string
  reason_codes?: string[]
  declared_allergen_conflicts?: string[]
  missing_acknowledgements?: string[]
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly reasonCodes: string[]

  constructor(status: number, code: string, message: string, reasonCodes: string[] = []) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.reasonCodes = reasonCodes
  }
}

const inrFormatter = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  maximumFractionDigits: 2,
})

export function formatInr(value: number | string): string {
  const num = typeof value === 'string' ? Number(value) : value
  if (!Number.isFinite(num)) {
    return `INR ${String(value)}`
  }
  return inrFormatter.format(num)
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  let rawText = ''
  try {
    rawText = await response.text()
  } catch {
    return new ApiError(response.status, 'REQUEST_FAILED', `Request failed (${response.status}).`)
  }

  if (!rawText) {
    return new ApiError(response.status, 'REQUEST_FAILED', `Request failed (${response.status}).`)
  }

  try {
    const parsed = JSON.parse(rawText) as { detail?: string | StructuredErrorDetail | unknown[] }
    const detail = parsed.detail
    if (typeof detail === 'string') {
      return new ApiError(response.status, `HTTP_${response.status}`, detail)
    }
    if (Array.isArray(detail) && detail.length > 0) {
      return new ApiError(
        response.status,
        'VALIDATION_ERROR',
        'Please check the entered fields and try again.',
        ['VALIDATION_ERROR'],
      )
    }
    if (detail && typeof detail === 'object') {
      const structured = detail as StructuredErrorDetail
      const code = structured.code ?? `HTTP_${response.status}`
      const msg = structured.message ?? `Request failed (${response.status}).`
      const reasons = Array.isArray(structured.reason_codes) ? structured.reason_codes : [code]
      return new ApiError(response.status, code, msg, reasons)
    }
  } catch {
    // Non-JSON response falls through to generic error message without raw dump.
  }

  return new ApiError(response.status, 'REQUEST_FAILED', `Request failed (${response.status}).`)
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  token?: string,
): Promise<T> {
  const headers = new Headers(options.headers)
  if (options.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const response = await fetch(path, { ...options, headers })
  if (!response.ok) {
    throw await parseErrorResponse(response)
  }
  return (await response.json()) as T
}

export function createEvalToken(payload: EvalTokenRequest): Promise<EvalTokenResponse> {
  return requestJson<EvalTokenResponse>('/api/eval/token', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function signup(payload: SignupRequest): Promise<AuthSessionResponse> {
  return requestJson<AuthSessionResponse>('/api/auth/signup', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function login(payload: LoginRequest): Promise<AuthSessionResponse> {
  return requestJson<AuthSessionResponse>('/api/auth/login', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function logout(token: string): Promise<void> {
  const headers = new Headers({ Authorization: `Bearer ${token}` })
  const response = await fetch('/api/auth/logout', { method: 'POST', headers })
  if (!response.ok && response.status !== 204) {
    throw await parseErrorResponse(response)
  }
}

export function getMe(token: string): Promise<UserAccountResponse> {
  return requestJson<UserAccountResponse>('/api/auth/me', {}, token)
}

export function updateProfile(
  token: string,
  payload: ProfileUpdateRequest,
): Promise<ProfileResponse> {
  return requestJson<ProfileResponse>(
    '/api/profile',
    {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
    token,
  )
}

export function sendChat(token: string, payload: ChatRequest): Promise<ChatResponse> {
  return requestJson<ChatResponse>(
    '/api/chat',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
    token,
  )
}

export function searchRestaurants(
  token: string,
  params: {
    city?: string
    cuisine?: string
    query?: string
    min_rating?: number
    max_price_band?: number
    max_eta_minutes?: number
    veg_only?: boolean
  } = {},
): Promise<SearchRestaurantsResponse> {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') {
      search.set(key, String(value))
    }
  }
  const suffix = search.toString() ? `?${search.toString()}` : ''
  return requestJson<SearchRestaurantsResponse>(`/api/restaurants${suffix}`, {}, token)
}

export function getMenu(token: string, restaurantId: string): Promise<MenuResponse> {
  return requestJson<MenuResponse>(
    `/api/restaurants/${encodeURIComponent(restaurantId)}/menu`,
    {},
    token,
  )
}

export function getCart(token: string): Promise<CartView> {
  return requestJson<CartView>('/api/cart', {}, token)
}

export function updateCartItem(
  token: string,
  dishId: string,
  quantity: number,
): Promise<CartView> {
  return requestJson<CartView>(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
    {
      method: 'PATCH',
      body: JSON.stringify({ quantity }),
    },
    token,
  )
}

export function removeCartItem(token: string, dishId: string): Promise<CartView> {
  return requestJson<CartView>(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
    {
      method: 'DELETE',
    },
    token,
  )
}

export function previewOrder(
  token: string,
  payload: {
    acknowledge_budget_exceeded?: boolean
    acknowledge_high_value?: boolean
    explicit_limit_inr?: number | null
    explicit_limit_mode?: 'at_most' | 'under'
  } = {},
): Promise<OrderPreviewResponse> {
  return requestJson<OrderPreviewResponse>(
    '/api/orders/preview',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
    token,
  )
}

export function placeOrder(token: string, confirmationId: string): Promise<OrderResponse> {
  return requestJson<OrderResponse>(
    '/api/orders',
    {
      method: 'POST',
      body: JSON.stringify({ confirmation_id: confirmationId }),
    },
    token,
  )
}

export function listOrders(token: string): Promise<OrderListResponse> {
  return requestJson<OrderListResponse>('/api/orders', {}, token)
}

export function trackOrder(token: string, orderId: string): Promise<OrderTrackingResponse> {
  return requestJson<OrderTrackingResponse>(
    `/api/orders/${encodeURIComponent(orderId)}`,
    {},
    token,
  )
}

export function cancelOrder(token: string, orderId: string): Promise<OrderTrackingResponse> {
  return requestJson<OrderTrackingResponse>(
    `/api/orders/${encodeURIComponent(orderId)}/cancel`,
    { method: 'POST' },
    token,
  )
}
