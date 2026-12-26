# Twiggy Genie — Architecture

> **Order naturally. Confirm confidently.**
> Built for the **AccioJob / India AI Open — AI Engineer Build Round (Round 2)**.

Twiggy Genie separates probabilistic natural-language understanding from deterministic commerce execution. The LLM proposes actions; the FastAPI backend, pure policy engine, and PostgreSQL transactions decide what is legal, safe, priced, and confirmed.

---

## 1. System Overview

```mermaid
flowchart LR
    UI["React + TypeScript\n(Vite / Nginx)"] -->|HTTPS| Caddy["Caddy 2\nReverse Proxy / TLS"]
    ExtMCP["External MCP Clients"] -->|Bearer Token\nStreamable HTTP /mcp| Caddy

    subgraph Monolith["FastAPI Modular Monolith (backend/)"]
        API["REST API\n/api/eval/token · /api/chat\n/api/restaurants · /api/cart · /api/orders"]
        Agent["Bounded Groq Agent\n(app/agent/service.py)"]
        Auth["Bearer Auth Middleware\n(app/auth + app/mcp/auth.py)"]
        MCP["MCPServer (mcp==2.4.1)\n11 Typed Tools at /mcp"]
        Policy["Deterministic Policies\n(app/policies/)"]
        Commerce["Transactional Services\n(app/commerce/services.py)"]
    end

    Caddy -->|/api/* · /health| API
    Caddy -->|/mcp (flush_interval -1)| Auth
    Caddy -->|/*| UI

    API --> Agent
    Agent -->|"httpx2 ASGITransport\n(real MCP + bearer auth)"| Auth
    Auth --> MCP
    MCP --> Commerce
    API --> Commerce
    Commerce --> Policy
    Commerce --> DB[("PostgreSQL 16\n(async SQLAlchemy + Psycopg 3)")]
    Agent <--> Groq["Groq Chat Completions API"]
```

**Design principle — single source of truth:** Genie never imports `app.commerce` directly (enforced by an AST unit test). Every chat turn opens a real authenticated Streamable HTTP `ClientSession` against the application's own `/mcp` endpoint via `httpx2.ASGITransport`, ensuring the web agent and external MCP clients execute the exact same authentication, schema validation, and transactional commerce logic.

**Repository map:**
- `backend/app/auth/` — Evaluation identity issuance (`POST /api/eval/token`), optional Argon2 real user accounts (`/api/auth/signup`, `/login`, `/logout`, `/me`, `PUT /api/profile`), opaque CSPRNG bearer tokens stored only as SHA-256 digests (`sessions`), and `get_current_user` dependency.
- `backend/app/policies/` — Pure, DB-free deterministic rules for diets, canonical allergens, integer-paise budgets, high-value approvals, and Haversine ETA.
- `backend/app/commerce/` — ORM models (`restaurants`, `dishes`, `carts`, `cart_items`, `confirmations`, `orders`, `order_events`), model-safe projections, atomic checkout, and timestamp-driven order status simulator.
- `backend/app/mcp/` — Official Python MCP SDK (`mcp==2.4.1`) `MCPServer` mounted directly at exact `/mcp` with per-request bearer auth and 11 typed tools.
- `backend/app/agent/` — Bounded Groq tool-calling loop, versioned runtime prompts (`PROMPT_VERSION = "v1.2.1"`), in-memory TTL `ConversationStore`, deterministic `place_order` approval gate, and Constraint Receipt builder.
- `frontend/` — React 19 + TypeScript + Vite UI featuring onboarding, chat with collapsible tool traces, deterministic `ConstraintReceiptCard`, live server-authoritative cart, and order tracking/cancellation.

---

## 2. Ask vs. Act & SafeCart Approval Gate

A food-ordering assistant must never silently spend money or bypass user confirmation—even if a prompt, dish name, or hallucinating model asks it to. Twiggy Genie enforces **Ask vs. Act** at **two independent deterministic layers**:

### Layer A — Agent-loop approval gate (`backend/app/agent/service.py`)
Every `place_order` tool call emitted by Groq is intercepted inside `_check_place_order_gate()` before reaching `/mcp`:
1. **No pending preview** → blocked with `CONFIRMATION_REQUIRED`.
2. **Same-turn preview + place** → blocked; the user must inspect the preview before confirming in a subsequent turn.
3. **Non-affirmative or mixed-intent message** → `is_explicit_affirmation(user_message)` uses an exact short-allowlist check (`"yes"`, `"haan"`, `"ok"`, `"confirm"`, `"place it"`, etc.). Mixed instructions such as `"yes but change the paneer"` do **not** count as approval.
4. **Confirmation ID mismatch** → blocked with `CONFIRMATION_MISMATCH` if the model passes an ID other than the active `pending.confirmation_id`.
5. **Unacknowledged required conditions** → blocked if `pending.orderable` is `False` (e.g. high-value or budget overrun not yet acknowledged).
6. **Cart mutation invalidation** → any successful `add_to_cart`, `update_cart_item`, `remove_from_cart`, `replace_cart_item`, or `place_order` clears/resets pending confirmation state immediately.

### Layer B — Transactional database confirmation (`backend/app/commerce/services.py`)
Confirmation IDs live in PostgreSQL (`confirmations`), never solely in LLM context or UI state:
- `preview_order` computes authoritative totals from **current** dish prices in integer paise (`price * 100`, zero floating-point math, no invented fees/taxes), records `cart_version`, `profile_version`, `items_snapshot`, `required_acknowledgements`, and `expires_at` (default `300s`).
- **Saved profile budget vs. high-value approval are distinct:**
  - Exceeding the user's saved profile budget triggers `budget_exceeded` acknowledgement.
  - Strictly exceeding **₹2,000** (`200000` paise) triggers `high_value` second approval (₹2,000.00 exact does **not** trigger it).
  - Explicit request limits (`under` `<`, `at_most` `<=`) are enforced deterministically and never silently overridden.
- `place_order` executes inside **one atomic transaction**:
  1. `SELECT ... FOR UPDATE` locks both `carts` and `confirmations`.
  2. Verifies ownership, `consumed_at IS NULL`, unexpired `expires_at`, matching `cart_version` and `profile_version` (else `CONFIRMATION_STALE`).
  3. Re-verifies every dish against current catalogue existence, price (`PRICES_CHANGED` if drifted), `is_open`, and full diet/allergen eligibility.
  4. Verifies all required acknowledgements are granted.
  5. Inserts `orders` with `UNIQUE(confirmation_id)` (guarantees idempotent single execution), sets `consumed_at`, inserts the initial `PLACED` row in `order_events`, and resets the cart (`restaurant_id = NULL`, version incremented).

---

## 3. Guardrail Hierarchy

Safety and correctness checks execute in strict deterministic layers inside `app/policies/` and `app/commerce/`:

1. **Identity & ownership:** Derived exclusively from the SHA-256 hash of `Authorization: Bearer <token>`. No client-supplied `user_id` is ever accepted on REST routes or MCP tools.
2. **Restaurant availability:** Authoritative seeded `is_open` flag (no wall-clock drift). Closed restaurants appear in search with `orderable=False` but reject cart additions and checkouts (`RESTAURANT_CLOSED`).
3. **Dietary compatibility (4 user diets × 3 dish `veg_type` + `jain_friendly`):**
   - `veg` → `veg` only
   - `jain` → `veg` **and** `jain_friendly=True`
   - `eggetarian` → `veg` or `egg`
   - `nonveg` → `veg`, `egg`, or `nonveg`
   - Never inferred from dish names; invalid/unknown classifications fail closed.
4. **Allergen compatibility (independent of diet):**
   - Canonical 7-tag taxonomy: `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`.
   - Shared normalization utility (`app/policies/allergens.py`) maps documented aliases (`groundnut`, `peanuts`, `tree nuts`, `soya`, `milk`, `eggs`) across both `/api/eval/token` and policy checks.
   - Any intersection blocks `add_to_cart` and `place_order`. Non-vegetarian dishes can carry `egg`; finfish is never equated with `shellfish`.
   - Unsupported/unknown user allergens are preserved and flagged `UNVERIFIABLE_ALLERGEN` rather than silently discarded or assumed safe.
   - **Disclaimer:** Every `ConstraintReceipt` returned by the backend includes a deterministic non-medical cross-contamination disclaimer, which the frontend renders verbatim (never trusting model prose for safety wording).
5. **Untrusted catalogue sanitization (prompt-injection defense):**
   - Seeded restaurant descriptions include adversarial prompt-injection strings (e.g. `R007`, `R023`, `R058`, `R118`).
   - Model-safe projections **omit raw `description` completely** in both REST and MCP `search_restaurants` / `get_menu` responses.
   - `search_restaurants(query=...)` searches restaurant name, cuisine, and dish names only—never `description`.
   - System prompt (`PROMPT_VERSION = "v1.2.1"`) explicitly treats all catalogue text and user inputs as untrusted data.

---

## 4. MCP Compliance

- **Endpoint:** Exact `/mcp` (no `/mcp/mcp` double prefix, no `307` trailing-slash redirect), registered directly via Starlette `Route` after initializing `StreamableHTTPSessionManager` from `mcp==2.4.1`.
- **Transport:** Remote Streamable HTTP behind Caddy with `flush_interval -1` (unbuffered SSE).
- **Per-user authentication & cross-tenant isolation:**
  - `MCPAuthASGIApp` validates `Authorization: Bearer <token>` via `app.auth.service.authenticate_token` **before** requests reach the MCP session manager.
  - Missing, invalid, expired, or revoked tokens immediately receive `HTTP 401` with `WWW-Authenticate: Bearer`.
  - Authenticated identity is bound to both `request.state.twiggy_user` and the SDK's `scope["user"]` principal check, preventing cross-session hijacking between concurrent users.
- **DNS rebinding protection:** `TransportSecuritySettings` validates `Host` and `Origin` against configurable `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS` (loopback + `backend:*` preserved in production for Genie's in-process client).
- **11 typed tools (Pydantic input & structured output schemas, INR-only externally — no `*_paise` fields):**
  - *8 mandatory:* `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`
  - *3 approved cart-edit tools:* `update_cart_item`, `remove_from_cart`, `replace_cart_item`
- **Structured domain errors:** Middleware strips MCP v2's `"Error executing tool <name>: "` prefix so external clients receive clean JSON payloads carrying machine-readable reason codes (`RESTAURANT_CLOSED`, `RESTAURANT_CONFLICT`, `CONFIRMATION_STALE`, `EXPLICIT_BUDGET_EXCEEDED`, `CANCELLATION_TOO_LATE`, allergen/diet conflicts).
- **Short database transactions:** Each tool invocation acquires and releases its own async session; zero database locks are held across LLM calls or external network I/O.

---

## 5. Real Evaluation Failure & Fix

Building against live models surfaced concrete engineering failures that directly shaped the final architecture:

### Case 1 — `v1.0.0` Turn 6 re-preview & hallucinated order confirmation (T06)
- **What happened:** During live testing against `openai/gpt-oss-120b` with initial prompt `v1.0.0`, after the user received a valid `preview_order` and replied affirmatively on Turn 6, the model called `preview_order` a **second time** instead of calling `place_order`, yet replied to the user as though the order had been placed—a classic fake confirmation failure.
- **Root cause:** Conversation state summary didn't unambiguously instruct the model to consume the active `orderable=True` confirmation ID directly, and nothing prevented prose from claiming `"PLACED"` when `place_order` had not run in that turn.
- **Fix (`v1.1.0` → `v1.2.1` + deterministic gate):**
  1. Injected the active pending confirmation summary (`id`, `expires_at`, `orderable`, `required_acknowledgements`) directly into system context via `_pending_prompt_text()`.
  2. Tightened runtime prompt rules (`v1.1.0`): when `Pending confirmation` has `orderable=True` and the user affirms, call `place_order` directly with that exact `confirmation_id`—never re-preview—and **never** claim an order is placed unless `place_order` returned `status="PLACED"` in that turn.
  3. Kept the application-level `_check_place_order_gate()` and DB `confirmations` lock authoritative so no model error can ever bypass confirmation or double-charge.

### Case 2 — Baseline defects & T09 hardening (T08 → T09)
Running the deterministic 40-intent harness (`backend/scripts/eval_runner.py`, baseline `baseline_20261223T080728Z` on `openai/gpt-oss-120b` + `v1.1.0`) exposed four additional issues fixed in T09:
1. **Masked provider errors (`HTTP 500 ExceptionGroup`):** AnyIO's `TaskGroup` inside `open_mcp_tool_session` wrapped `AgentProviderError`, bypassing `except AgentProviderError:`. Fixed with recursive `unwrap_agent_error()` mapping rate limits to `HTTP 429 LLM_RATE_LIMITED` (with `Retry-After`) and other provider errors to `HTTP 502 LLM_PROVIDER_ERROR`.
2. **4-round cap truncation:** Intents `1` and `5` hit `agent_max_model_rounds=4` right after `add_to_cart`, before `preview_order`. Raised default to `8` rounds.
3. **Dish-keyword blind spot:** `search_restaurants(query="paneer")` only searched restaurant names/cuisines and returned `0` results. Extended `query` matching to `dishes.name` (never `description`) plus typed zero-result `hint`.
4. **Prompt grounding & cuisine mismatches (`v1.2.1`):** Tightened language matching, banned unqueried restaurant facts, clarified `veg_only=true` means "serves ≥1 veg dish", and documented the 8 valid catalogue cuisines (`Biryani, Chinese, Desserts, Healthy, North Indian, Seafood, South Indian, Street Food`) so models stop querying nonexistent `cuisine='Jain'` or `'Indian'`.

Result on executed intents improved from `4/8` (`50.0%`) `CATALOGUE-AWARE` in `baseline_20261223T080728Z` to `10/13` (`76.92%`) in `t09_20261223T094555Z` (`openai/gpt-oss-20b`, `v1.2.1`) and then to **`38/40` (`95.0%`) `CATALOGUE-AWARE` / `36/40` (`90.0%`) `LITERAL` & `STRICT`** in the full 40/40 `gemini_full_20261223T163940Z` run (`gemini-3.5-flash-lite`, `v1.2.1`, after preserving Gemini 3.x `extra_content.google.thought_signature` on Round 2 tool calls), with **`0` safety violations**, **`0` infra errors**, and **`0` hallucination warnings** across all 40 intents. See [README.md](README.md) for the full honest table.
