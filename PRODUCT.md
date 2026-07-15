# Product

## Register

product

## Users

Individual fund investors who use a local Streamlit workstation with a
mandatory remote AI decision brain. They hold a small set of OTC funds, want a
clear daily action list, and accept that the product does not work as an
investment advisor without a configured remote model.

## Product Purpose

Turn noisy fund and market data into a personal decision loop:

1. Local code collects a pure **fact pack** (holdings, NAV, market numbers,
   objective metrics, watchlist candidates, data freshness).
2. Remote AI alone decides hold / sell / take-profit / DCA / buy / watch.
3. The user previews impact, records handling, and may write execution back to
   local holdings for bookkeeping.
4. Later review checks whether decisions aged well.

Success means the user can answer: what matters today, what changed, whether
data is trustworthy, how much an action would move the portfolio, and which
records need follow-up — without stitching metrics by hand and without a second
local "rule brain" competing with the AI.

## Decision Constitution

- **AI is the only investment judge.** Buy, sell, add, DCA, and hold conclusions
  come only from remote AI structured output.
- **Local modules supply facts and arithmetic only.** No recommendation labels
  such as "可以加仓" or "建议止损" as product decisions. Local composite scores,
  tech-signal labels, entry scores, multi-signal bands, and scan ranks are
  **removed from the main product path** (facts_only).
- **No local fallback brain.** If remote AI is disabled, misconfigured, or
  fails, the product pauses investment conclusions. It must not invent buy/sell
  actions from rules.
- **User confirms execution.** The product never places real broker or Alipay
  orders. Optional local portfolio write-back is bookkeeping only.
- **Scheduled DCA is reminder-only and AI-independent.** Each scheduled date has
  a stable event identity. Opening a page never mutates cost or shares. A DCA
  ledger row is written only after the user verifies the actual date, amount,
  and NAV or shares; marking one event skipped changes no holding arithmetic.
- **Missing AI coverage is not a hold decision.** Any holding omitted from a
  model response is shown as pending AI review with local-fact provenance.
- **Discipline lines are numeric facts.** User-configured take-profit / stop-loss
  thresholds are reported as levels and distances, not auto-promoted into a
  final sell plan without AI.

## Brand Personality

Calm, analytical, and trustworthy. The interface should feel like a focused
investment workstation rather than a marketing site or decorative demo.

## Anti-references

Avoid default Streamlit radio controls, oversized emoji titles, excessive
gradients, loose whitespace, nested card piles, cramped five-card signal grids,
and visuals that imply precision beyond the underlying data. Avoid casino-like
trading colors or anything that looks like promotional financial advice. Avoid
UI copy that presents local scores as buy/sell authority.

## Design Principles

- Put the AI decision first: **one primary action for today** should dominate the
  console; secondary actions stay collapsed.
- Show AI provenance next to conclusions: provider, model, generated time, and
  whether the result is from same-day cache; allow force-refresh.
- Keep cold start short: enable remote AI → paste a few holdings → generate
  today's action. Empty or AI-off states must explain the next step, not a wall
  of metrics.
- Ledger arithmetic (weights, rebalance math, discipline line distances, NAV
  stats) may appear folded. Local score engines are off on the main path.
  When any residual local material disagrees with AI, AI wins.
- Make data trust explicit: cached, missing, or degraded sources appear near the
  decision, not buried in settings.
- Preview execution impact before commitment; default write-back on "executed"
  for local bookkeeping only, except DCA facts which must use the event-scoped
  confirmation center rather than an AI action card.
- Treat user handling as part of the product: executed, skipped, delayed review,
  and disagreement notes feed a 7-day follow-up and simple win-rate readout.
- Research answers lead with three lines: verdict / rhythm / risk; details expand.
- Treat local governance as a first-class surface: corrupted JSON, stale pending
  orders, duplicate holdings, backups, and caches should be visible without
  editing files by hand.
- Keep dense data calm: clear hierarchy, restrained surfaces, consistent spacing.
- Preserve caution: copy and color support analysis, not impulsive trading.
- Advice style (conservative / balanced / aggressive) is prompt context for the
  AI only; local code must not upgrade observe/pause into buy.
- Work inside Streamlit pragmatically: improve shell and components without a
  large frontend rewrite.

## Current Line

- **v7.1 (formal layered release)**: the stable root entry remains `app.py`,
  while all business code lives under `src/yaoniu_fund/`; release verification
  isolates runtime data, builds the wheel in CI, and publishes direct runtime
  dependency metadata without changing ledger or AI-only behavior.
- **v7.0 (trusted release baseline)**: security, local-data, ledger side-effect,
  version metadata, dependency, and wheel-build checks form the release baseline.
- **v6.5.1 (ledger write-back quality)**: AI buy/sell and pending purchase
  confirmation require actual NAV or shares and preserve the actual confirmation
  date; transaction IDs own retry idempotency while identical facts may form a
  later new transaction; closed holdings keep execution history; destructive
  clear fails closed if backup cannot be saved; valuation is read-only.
- **v6.5 (DCA confirmation center)**: stable per-date events, actual NAV/shares
  verification, atomic holding and ledger updates, retry idempotency, preserved
  pending history across plan edits, and no DCA write-back from AI action cards.
- **v6.4.2 (security and ledger consistency maintenance)**: loopback-only
  service, redacted private backups, confirmation-only DCA write-back, explicit
  AI coverage gaps, and write-back-before-history consistency.
- **v6.4 (personal final)**: watchlist, AI failure diagnosis + retry, writeback
  ledger, stale NAV alerts, cache badge, lean console, due-review PnL table,
  backup nudge. Solo use only — no SaaS / multi-tenant.
- **v6.3**: facts_only — purge local score/signal/scan algorithms.
- **v6.2**: daily "one thing", cold start, day cache, quick holdings paste.
- **v6.1**: AI-only decision constitution (no local fallback brain).

## Accessibility & Inclusion

Target readable contrast for body text and state labels. Do not rely on color
alone for bullish, bearish, warning, or neutral states. Keep motion minimal and
non-essential. Layouts should remain usable on common laptop widths and narrow
tablet/mobile widths.
