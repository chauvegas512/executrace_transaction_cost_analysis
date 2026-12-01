# EXECUTRACE
## Institutional Order-level Transaction Cost Analysis (TCA)

**Product specification and implementation blueprint**  
**Scope:** Order-level TCA for Vietnamese listed equities  
**Data:** VPBankS NEO API + simulated and user-entered data  
**MVP stack:** Python, SQLite, Streamlit, Pandas, Plotly

---

## 1. Product overview

EXECUTRACE measures, attributes and explains the costs incurred when executing an individual parent order. Its users are asset managers, investment funds, institutional trading desks and brokerage execution teams.

The product answers four questions:
1. How much did this order cost relative to the investment decision?
2. Which components contributed to the cost?
3. How did execution compare with relevant benchmarks?
4. What can the trader learn for future orders?

### MVP scope
- BUY and SELL parent orders.
- Multiple child orders and execution fills per parent order.
- Decision, arrival and evaluation prices.
- Implementation Shortfall and cost decomposition.
- Fill rate, average execution price, spread and VWAP comparison where data permits.
- NEO data ingestion plus simulated/user-entered data.
- Explicit data provenance: `NEO`, `SIMULATED`, `USER_INPUT`.

Not in the first MVP: automatic execution, broker rankings, full-depth order-book analytics, portfolio-level TCA or causal market-impact claims.

## 2. User workflow and data hierarchy

**Parent Order** is the investment decision being evaluated. **Child Orders** are submitted slices. **Fills** are individual executions.

1. Create parent order and record decision price/time.
2. Capture arrival time and market snapshot.
3. Associate child orders and fills with the parent order.
4. Capture evaluation price at the chosen deadline.
5. Calculate TCA and quality metrics.
6. Review cost attribution, data quality and report.

Do not aggregate away fill timestamps and prices.

## 3. Methodology

### 3.1 Benchmarks

| Benchmark | Meaning | Purpose |
|---|---|---|
| Decision price (`P_d`) | Price when investment decision was made | Primary benchmark for total IS |
| Arrival price (`P_a`) | Market reference when execution begins | Separates delay and execution costs |
| Evaluation price (`P_T`) | Market price at evaluation/deadline | Values unfilled quantity |
| VWAP | Market volume-weighted average over execution interval | Secondary execution benchmark |
| Midpoint | `(best_bid + best_ask) / 2` | Spread analysis |

Decision price and arrival price are distinct. Store their timestamps separately.

### 3.2 Sign convention

`s = +1` for BUY and `s = -1` for SELL. Positive cost is adverse to the investor; negative cost is favorable relative to the selected benchmark.

### 3.3 Quantities

Let `Q` be target quantity, `q_i` fill quantity, `P_i` fill price.

\[
Q_{exec}=\sum_i q_i,\quad Q_{unfilled}=\max(Q-Q_{exec},0)
\]

\[
P_{avg}=\frac{\sum_iq_iP_i}{Q_{exec}}
\]

\[
FillRate=\frac{Q_{exec}}{Q}\times100\%
\]

Average price is undefined when no shares are filled.

### 3.4 Implementation Shortfall

\[
IS=s\left[\sum_iq_i(P_i-P_d)+Q_{unfilled}(P_T-P_d)\right]+F
\]

`F` is total commissions, taxes and other explicit fees.

\[
IS_{bps}=\frac{IS}{Q P_d}\times10,000
\]

Use target notional as the denominator because unfilled quantity remains part of the original decision.

### 3.5 Cost decomposition

Using one arrival price `P_a` and evaluation price `P_T`:

\[
DelayCost=sQ(P_a-P_d)
\]

\[
ExecutionCost=s\sum_iq_i(P_i-P_a)
\]

\[
OpportunityCost=sQ_{unfilled}(P_T-P_a)
\]

\[
ExplicitCost=F
\]

\[
IS=DelayCost+ExecutionCost+OpportunityCost+ExplicitCost
\]

This is a documented attribution convention. It separates price movement before arrival from execution after arrival and the unfilled quantity after arrival.

### 3.6 Execution-quality metrics

**Quoted spread**

\[
QuotedSpread_{bps}=\frac{Ask-Bid}{(Ask+Bid)/2}\times10,000
\]

**Effective spread per fill**

\[
EffectiveSpread_{bps,i}=\frac{2s(P_i-M_i)}{M_i}\times10,000
\]

`M_i` is the midpoint immediately before or at the fill, using a consistent timestamp rule.

**Market VWAP**

\[
VWAP=\frac{\sum_jP_jV_j}{\sum_jV_j}
\]

**VWAP cost**

\[
VWAPCost_{bps}=s\frac{P_{avg}-VWAP}{VWAP}\times10,000
\]

VWAP requires market-wide traded volume and value over the exact execution interval. It cannot be inferred from a top-of-book snapshot alone.

### 3.7 Market impact limitation

A price move after a fill does not prove that the order caused it. The MVP may show a **post-trade price movement proxy**:

\[
ImpactProxy_{bps}=s\frac{M_{t+h}-M_t}{M_t}\times10,000
\]

Label it as a proxy, not causal market impact. A causal estimate requires a stronger design, controls for market-wide movements and adequate historical intraday data.

### 3.8 Data-quality rules
- Reject non-positive prices and quantities.
- Flag fills exceeding parent target quantity.
- Flag missing decision, arrival or evaluation prices; never silently substitute.
- Preserve source timestamps and document timezone handling.
- Match fills to valid market snapshots within a defined time tolerance.
- Never use future snapshots for fill-time midpoint.
- Store source and ingestion timestamp.
- Separate actual NEO records from simulated and manually entered records.

## 4. Data schema

### `parent_orders`
`parent_order_id` (PK), `account_id`, `symbol`, `side`, `target_qty`, `decision_price`, `decision_time`, `arrival_price`, `arrival_time`, `evaluation_price`, `evaluation_time`, `status`, `source`.

### `child_orders`
`child_order_id` (PK), `parent_order_id` (FK), `neo_order_id`, `order_type`, `order_qty`, `limit_price`, `submit_time`, `last_update_time`, `order_status`, `source`.

### `execution_fills`
`fill_id` (PK), `child_order_id` (FK), `execution_time`, `execution_price`, `execution_qty`, `commission`, `tax`, `other_fees`, `source`.

### `market_snapshots`
`snapshot_id` (PK), `symbol`, `timestamp`, `bid_price_1`, `bid_volume_1`, `ask_price_1`, `ask_volume_1`, `last_price`, `total_volume`, `total_value`, `source`.

### `market_observations`
Provider-neutral observations with separate `data_timestamp` and `received_at`, OHLCV/quote fields, source type, quality status and market session. The source observation ID is stable and duplicate imports are ignored.

### `post_trade_observations`
Immutable-by-source horizon benchmarks for a parent order, including the final-fill reference price, observed price, provider observation ID, timestamps, quality and session. Alternative horizons are not written into the original `parent_orders.evaluation_price` or `tca_results`.

### `tca_results`
`parent_order_id` (FK), `methodology_version`, `result_json`, `calculation_time`.

```mermaid
erDiagram
    PARENT_ORDERS ||--o{ CHILD_ORDERS : contains
    CHILD_ORDERS ||--o{ EXECUTION_FILLS : generates
    PARENT_ORDERS ||--o{ MARKET_SNAPSHOTS : references
    PARENT_ORDERS ||--o| TCA_RESULTS : produces
```

## 5. NEO API and hybrid data approach

### Candidate NEO data
- `stockInfo` market stream: best bid/ask, displayed quantities, last price and cumulative volume/value.
- `marketVolume`: broader market/index volume context.
- Trading Stream: order lifecycle updates.
- `/trading/orderBook`: current-day order information and execution details, subject to permissions and payload contract.
- `/trading/orders`: order submission; not required for analytical MVP.

Treat `stockInfo` as top-of-book data, not full market depth. Verify current endpoint names, entitlements, payload fields, authentication, MFA and rate limits against current provider documentation before implementation.

### Data that must be supplied or simulated
- Decision price and decision time: user input or upstream OMS.
- Parent order ID: EXECUTRACE or upstream OMS.
- Evaluation price: captured market snapshot at evaluation deadline.
- Fees and taxes: configured fee schedule or explicit assumptions.
- Historical intraday data: collected prospectively or licensed from a suitable source if required.
- NEO `stockInfo` post-market delivery and historical per-stock OHLCV API are not confirmed by the current integration; post-trade horizons are only available when matching observations have been collected/imported.

Every record carries `NEO`, `SIMULATED` or `USER_INPUT`. Reports disclose data provenance and must never present simulated fills as actual executions.

```mermaid
flowchart TD
    A["NEO Market Stream"] --> D["Normalize and validate"]
    B["NEO Trading Stream / orderBook"] --> D
    C["User input and simulator"] --> D
    D --> E["Unified data store"]
    E --> F["TCA calculation engine"]
    F --> G["Dashboard and order report"]
```

## 6. Prototype specification

### Screen 1 — Create Parent Order
Inputs: symbol, side, target quantity, decision price/time, evaluation deadline. Arrival price/time should be captured from a market snapshot when available.

### Screen 2 — Execution Monitor
Show order status, target/executed/remaining quantity, average fill price, fill rate, arrival price, current midpoint and fill timeline.

### Screen 3 — TCA Analysis
Show IS (VND and bps), delay/execution/opportunity/explicit cost, average execution price, fill rate, quoted/effective spread where valid, VWAP cost only where market-wide data exists, provenance and warnings.

### Screen 4 — Order Report
Export order metadata, benchmark definitions, fills, cost decomposition, market context, data-quality flags and methodology version.

### Suggested stack

| Layer | Technology |
|---|---|
| UI | Streamlit |
| Calculation engine | Python |
| Data processing | Pandas / NumPy |
| Storage | SQLite initially; PostgreSQL later |
| Charts | Plotly |
| NEO connection | WebSocket + REST |
| Testing | pytest |

## 7. Simulation and validation

Build an event-driven simulator; do not generate arbitrary random fills. Scenarios:
1. High liquidity / narrow spread.
2. Low liquidity / wide spread.
3. Rising market.
4. Falling market.
5. Large order relative to market volume.
6. Short deadline / partial fill.

The simulator must not use future information to decide current fills. It is a simplified model, not an exchange matching-engine replica.

### Formula test cases

| Test | Expected behavior |
|---|---|
| BUY fills above decision price | Adverse IS increases |
| SELL fills below decision price | Adverse IS increases |
| BUY fills below decision price | IS may be favorable |
| SELL fills above decision price | IS may be favorable |
| Fully filled order | Opportunity cost = 0 |
| No fills | Execution cost = 0; opportunity cost may remain |
| No explicit fees | Explicit cost = 0 |
| Fills exceed target | Validation error |

A 100-order test set across scenarios is a proposed prototype sample, not a statistically representative market sample.

### Real-data validation
- Reconcile NEO order events and order-book records.
- Verify fill prices, quantities and timestamps.
- Measure missing snapshot rate around fills.
- Check duplicate/out-of-order events.
- Trace each reported metric to source records.
- Compare outputs against independent hand calculations.

## 8. MVP acceptance checklist

- [ ] Create parent orders and record decision benchmarks.
- [ ] Store multiple child orders per parent.
- [ ] Store individual fills with timestamps and fees.
- [ ] Store market snapshots and provenance.
- [ ] Calculate average execution price and fill rate.
- [ ] Calculate IS for BUY and SELL.
- [ ] Decompose delay, execution, opportunity and explicit costs.
- [ ] Calculate quoted/effective spread when valid snapshots exist.
- [ ] Calculate VWAP cost only when market-wide data is available.
- [ ] Distinguish NEO, simulated and user-input data.
- [ ] Display data-quality warnings.
- [ ] Export reproducible order-level report.
- [ ] Pass unit tests and scenario validation.

## 9. Development roadmap

| Phase | Work | Deliverable |
|---|---|---|
| 1 | Finalize benchmark definitions and methodology | TCA methodology |
| 2 | Implement formulas, schema, validation and tests | Tested Python engine |
| 3 | Build event-driven simulator | Reproducible sample data |
| 4 | Build dashboard and report | Functional Streamlit prototype |
| 5 | Integrate NEO data with approved credentials | Live ingestion |
| 6 | Reconcile and validate actual data | Validation report |

**Product positioning:** EXECUTRACE is an order-level execution cost measurement and attribution platform. Its defensible value is an auditable connection between investment decisions, execution events and market conditions—not an unsupported claim that it automatically reduces trading costs.
