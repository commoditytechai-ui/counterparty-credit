# Counterparty Credit methodology (reference)

**Version:** `ccr-ref-1.3`  ·  source of truth: `src/counterparty_credit/methodology.py`

Open *reference* methodology. Engine runs it by default; `CCR_METHODOLOGY=<file.json>` overrides only what it states.

## Factors & weights

- **F1 Balance-sheet strength** — 20%  ·  *implemented*
- **F2 Liquidity / collateral resilience** — 25% ◆ signature  ·  *v0 proxy — collateral-stress model pending*
- **F3 Market-implied risk** — 15%  ·  *implemented*
- **F4 Business-mix / commodity exposure** — 25% ◆ signature  ·  *taxonomy in reference; adapter reads `anchor`*
- **F5 Event / news** — 15%  ·  *implemented*
- F6 transition/regulatory: **overlay** (±5 cap)

## Bands

- **Strong** (≥ 80) — Full credit lines; standard terms.
- **Stable** (≥ 65) — Standard terms; routine monitoring.
- **Watch** (≥ 50) — Tighten terms or request collateral; review quarterly.
- **Stressed** (≥ 35) — Cap or reduce exposure; require collateral.
- **Distressed** (floor) — Exit / no new exposure; escalate.

## Sub-score curves (implemented factors)

### F1 — Balance-sheet strength
- *Leverage (Debt/EBITDA)* (lower better, weight 0.45): 2→95, 3→85, 4→70, 5→56, 6→44, 7→32, 8→20, 10→10
- *Coverage (EBITDA/Interest)* (higher better, weight 0.4): 1→10, 1.5→26, 2→40, 3→55, 4→68, 6→80, 8→88, 12→95
- *Liquidity (current ratio)* (higher better, weight 0.15): 0.6→28, 0.8→45, 1→60, 1.2→72, 1.5→85, 2→92

### F2 — Liquidity / collateral resilience
- *Cash ÷ total debt* (higher better, weight 0.55): 0.05→20, 0.1→38, 0.2→58, 0.35→75, 0.5→88, 0.75→95
- *Cash ÷ current liabilities* (higher better, weight 0.45): 0.1→25, 0.25→45, 0.5→65, 0.75→80, 1→90

### F3 — Market-implied risk
- *Distance-to-default (σ)* (higher better, weight 0.7): 0.5→12, 1→25, 2→45, 3→62, 4→76, 6→90
- *Equity vol overlay (90d annualized)* (lower better, weight 0.3): 0.2→88, 0.35→70, 0.5→52, 0.7→34, 1→15

## F5 event model

Base **70**; one delta per matched material event, clamped 0–100:
- negative: downgrade -15, covenant breach -30, going concern -30, default -35, bankruptcy -40, outage -10, litigation -10, investigation -12, regulatory penalty -12, dividend cut -10
- positive: refinancing +8, liquidity upsize +8, upgrade +6, positive outlook +6

## Business-mix taxonomy (F4 input)

Health **anchor**, 0–100, **higher = more credit-insulated** (this replaces the pre-1.3 `exposure` table, which ran the other way). F4 carries structural business-mix signal only; name-specific financial nuance lives in F1/F2/F3.

- **regulated** — anchor 85: Rate-based; cost recovery insulates earnings from prices.
- **mostly_regulated** — anchor 72: Regulated core with a modest merchant/retail sleeve.
- **fee_based_midstream** — anchor 65: Take-or-pay / fee-based pipelines; some spread & volume risk.
- **contracted_gen** — anchor 58: Generation largely under PPAs; contracted cash flows.
- **merchant_ipp** — anchor 45: Earnings swing directly with power prices.
- **marketer_retail** — anchor 35: Pure commodity, load, and collateral risk.

Per-name overrides (validated): NEE 65 (regulated FPL + large merchant renewables), SRE 68 (LNG length), ET 60 (commodity-sensitive midstream segments), TLN 40 (restructuring history). PG&E stays at the regulated anchor (85); wildfire liability is an F6 overlay, not F4.

## Policies

- Missing data: **redistribute**  ·  Staleness: > **400d** flagged
- Disclaimer: Decision-support, not a credit rating. Transparent public-data methodology; outputs are explainable and intended for human review.
