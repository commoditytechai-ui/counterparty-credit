"""Counterparty Credit — the Methodology config object.

The scoring engine reads weights, curves, bands, taxonomy, and policies from a Methodology
instance instead of module constants. `Methodology.default()` *is* the open reference
methodology; `from_worksheet()` overlays the c0 worksheet's JSON export onto it, so a custom
methodology only states its overrides and inherits everything else from the reference.

This is what makes "change it later" and "users bring their own methodology" cheap: a new
methodology is a different config, not different code. Every result carries `version`, so a
custom config is visibly not the reference.

Metrics carry a stable `key` (e.g. "leverage") that the engine binds to; the worksheet edits
anchors/weights of those metrics by position. The reference order is fixed here.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, replace
from pathlib import Path

from counterparty_credit.schema import Band

log = logging.getLogger("counterparty_credit.methodology")

# 1.3: F4 business-mix wired in; taxonomy moved from inverted `exposure` (higher = worse)
# to health `anchor` (higher = better) on a six-bucket scheme; F5 word-boundary matching.
DEFAULT_VERSION = "ccr-ref-1.3"


@dataclass(frozen=True)
class Metric:
    key: str          # stable engine binding
    label: str
    direction: str
    weight: float     # share within its factor
    anchors: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class Factor:
    id: str
    name: str
    weight: float     # share of the cross-factor composite
    signature: bool
    metrics: tuple[Metric, ...]


@dataclass(frozen=True)
class BandSpec:
    name: str
    minimum: float
    action: str


@dataclass(frozen=True)
class Bucket:
    bucket: str
    anchor: float   # health anchor, 0–100, HIGHER = more credit-insulated (not exposure)
    notes: str


@dataclass(frozen=True)
class Methodology:
    version: str
    factors: dict[str, Factor]
    bands: tuple[BandSpec, ...]
    taxonomy: tuple[Bucket, ...]
    missing_data: str
    staleness_days: int
    disclaimer: str
    f6_mode: str = "overlay"
    f6_cap: float = 5.0
    f5_base: float = 70.0
    f5_events: tuple[tuple[str, float], ...] = ()
    # Per-event gating, evaluated within a single headline (see scoring.score_f5).
    # context:    the event only counts if one of these words also appears — used to
    #             separate credit meaning from operational meaning of the same word.
    # exclusions: the event never counts if one of these words appears.
    f5_context: tuple[tuple[str, tuple[str, ...]], ...] = ()
    f5_exclusions: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def f5_context_for(self, key: str) -> tuple[str, ...]:
        return next((v for k, v in self.f5_context if k == key), ())

    def f5_exclusions_for(self, key: str) -> tuple[str, ...]:
        return next((v for k, v in self.f5_exclusions if k == key), ())

    # --- engine accessors --------------------------------------------------
    def metric(self, factor_id: str, key: str) -> Metric | None:
        f = self.factors.get(factor_id)
        if not f:
            return None
        return next((m for m in f.metrics if m.key == key), None)

    def band_for(self, score: float) -> Band:
        for b in sorted(self.bands, key=lambda x: x.minimum, reverse=True):
            if score >= b.minimum:
                return Band(b.name)
        return Band(self.bands[-1].name)

    def implemented_weight(self, factor_id: str, implemented: list[str]) -> float:
        """Effective composite weight after renormalizing over implemented factors."""
        present = sum(self.factors[f].weight for f in implemented if f in self.factors)
        if present == 0 or factor_id not in self.factors:
            return 0.0
        return self.factors[factor_id].weight / present

    # --- construction ------------------------------------------------------
    @classmethod
    def default(cls) -> "Methodology":
        return _REFERENCE

    @classmethod
    def from_worksheet(cls, data: dict) -> "Methodology":
        """Overlay a c0 worksheet JSON export onto the reference. Missing keys inherit."""
        ref = _REFERENCE

        # factors: override cross-weight; override each metric's anchors by position.
        # If the worksheet supplies a "factors" map, its keys define the roster (absent =
        # excluded). If it omits "factors" entirely, inherit the full reference roster.
        factors: dict[str, Factor] = {}
        wfac = data.get("factors")
        wcurves = data.get("curves", {})
        roster = set(wfac) if wfac is not None else set(ref.factors)
        for fid, rf in ref.factors.items():
            if fid not in roster:
                continue  # factor toggled off in the worksheet
            weight = float((wfac or {}).get(fid, {}).get("weight", rf.weight))
            metrics = list(rf.metrics)
            wm = wcurves.get(fid, {}).get("metrics", [])
            for i, m in enumerate(metrics):
                if i < len(wm) and wm[i].get("anchors"):
                    metrics[i] = replace(m, anchors=_coerce_anchors(wm[i]["anchors"]))
            factors[fid] = replace(rf, weight=weight, metrics=tuple(metrics))

        bands = tuple(
            BandSpec(b["name"], float(b.get("min", b.get("minimum", 0))), b.get("action", ""))
            for b in data.get("bands", [])
        ) or ref.bands

        taxonomy = tuple(
            Bucket(t["bucket"], float(_anchor_of(t)), t.get("notes", ""))
            for t in data.get("taxonomy", [])
        ) or ref.taxonomy

        f6 = data.get("f6", {})
        f5_events = data.get("f5_events")
        f5_ctx = data.get("f5_context")
        f5_exc = data.get("f5_exclusions")
        return cls(
            version=data.get("version", "tenor-custom"),
            factors=factors or ref.factors,
            bands=bands, taxonomy=taxonomy,
            missing_data=data.get("missing_data", ref.missing_data),
            staleness_days=int(data.get("staleness_days", ref.staleness_days)),
            disclaimer=data.get("disclaimer", ref.disclaimer),
            f6_mode=f6.get("mode", ref.f6_mode),
            f6_cap=float(f6.get("cap", ref.f6_cap)),
            f5_base=float(data.get("f5_base", ref.f5_base)),
            f5_events=tuple((str(k), float(v)) for k, v in f5_events) if f5_events else ref.f5_events,
            f5_context=_coerce_terms(f5_ctx) if f5_ctx else ref.f5_context,
            f5_exclusions=_coerce_terms(f5_exc) if f5_exc else ref.f5_exclusions,
        )

    @classmethod
    def load(cls, path: str | Path) -> "Methodology":
        return cls.from_worksheet(json.loads(Path(path).read_text()))

    def to_dict(self) -> dict:
        """Serialize to the worksheet/engine JSON shape. Round-trips via from_worksheet."""
        return {
            "version": self.version,
            "factors": {fid: {"name": f.name, "weight": f.weight, "signature": f.signature}
                        for fid, f in self.factors.items()},
            "f6": {"mode": self.f6_mode, "cap": self.f6_cap},
            "bands": [{"name": b.name, "min": b.minimum, "action": b.action} for b in self.bands],
            "curves": {fid: {"signature": f.signature, "metrics": [
                {"key": m.key, "label": m.label, "direction": m.direction,
                 "weight": m.weight, "anchors": [list(a) for a in m.anchors]}
                for m in f.metrics]} for fid, f in self.factors.items()},
            "taxonomy": [{"bucket": t.bucket, "anchor": t.anchor, "notes": t.notes}
                         for t in self.taxonomy],
            "missing_data": self.missing_data,
            "staleness_days": self.staleness_days,
            "disclaimer": self.disclaimer,
            "f5_base": self.f5_base,
            "f5_events": [list(e) for e in self.f5_events],
            "f5_context": {k: list(v) for k, v in self.f5_context},
            "f5_exclusions": {k: list(v) for k, v in self.f5_exclusions},
        }


def _coerce_anchors(rows) -> tuple[tuple[float, float], ...]:
    return tuple((float(x), float(s)) for x, s in rows)


def _coerce_terms(d) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Accept {event: [terms]} or [[event, [terms]]] from a worksheet."""
    items = d.items() if isinstance(d, dict) else d
    return tuple((str(k), tuple(str(t).lower() for t in v)) for k, v in items)


def _anchor_of(row: dict) -> float:
    """Read a taxonomy row's health anchor. A row that still carries the pre-1.3 `exposure`
    key is an inverted (higher = worse) table; reading it as an anchor would silently flip
    every F4 score, so we refuse it loudly instead."""
    if "anchor" in row:
        return row["anchor"]
    if "exposure" in row:
        raise ValueError(
            f"taxonomy bucket {row.get('bucket', '?')!r} uses the pre-1.3 'exposure' key "
            "(inverted). Convert to a health 'anchor' (higher = more credit-insulated)."
        )
    raise KeyError(f"taxonomy bucket {row.get('bucket', '?')!r} has no 'anchor'.")


def active() -> Methodology:
    """The methodology the server runs. Operator config via CCR_METHODOLOGY=<path.json>."""
    p = os.environ.get("CCR_METHODOLOGY")
    if p:
        try:
            return Methodology.load(p)
        except Exception as e:
            # Fall back to the reference rather than fail closed — but say so, so an operator
            # never runs on the reference believing their custom file loaded.
            log.warning("CCR_METHODOLOGY=%s failed to load (%s); using reference %s.",
                        p, e, DEFAULT_VERSION)
    return Methodology.default()


# --- THE REFERENCE METHODOLOGY (reproduces P2's exact numbers) --------------
_REFERENCE = Methodology(
    version=DEFAULT_VERSION,
    factors={
        "F1": Factor("F1", "Balance-sheet strength", weight=0.20, signature=False, metrics=(
            Metric("leverage", "Leverage (Debt/EBITDA)", "lower better", 0.45,
                   ((2.0, 95), (3.0, 85), (4.0, 70), (5.0, 56), (6.0, 44), (7.0, 32), (8.0, 20), (10.0, 10))),
            Metric("coverage", "Coverage (EBITDA/Interest)", "higher better", 0.40,
                   ((1.0, 10), (1.5, 26), (2.0, 40), (3.0, 55), (4.0, 68), (6.0, 80), (8.0, 88), (12.0, 95))),
            Metric("liquidity", "Liquidity (current ratio)", "higher better", 0.15,
                   ((0.6, 28), (0.8, 45), (1.0, 60), (1.2, 72), (1.5, 85), (2.0, 92))),
        )),
        # F2 v0: a liquidity-resilience PROXY from clean EDGAR figures. The locked
        # stress-coverage / days-liquidity model needs revolver capacity + a modeled peak
        # collateral call (the flagged assumption) — data beyond XBRL. Swap in when available.
        "F2": Factor("F2", "Liquidity / collateral resilience", 0.25, True, (
            Metric("cash_to_debt", "Cash ÷ total debt", "higher better", 0.55,
                   ((0.05, 20), (0.10, 38), (0.20, 58), (0.35, 75), (0.50, 88), (0.75, 95))),
            Metric("cash_to_cl", "Cash ÷ current liabilities", "higher better", 0.45,
                   ((0.10, 25), (0.25, 45), (0.50, 65), (0.75, 80), (1.00, 90))),
        )),
        "F3": Factor("F3", "Market-implied risk", 0.15, False, (
            Metric("dtd", "Distance-to-default (σ)", "higher better", 0.70,
                   ((0.5, 12), (1.0, 25), (2.0, 45), (3.0, 62), (4.0, 76), (6.0, 90))),
            Metric("vol", "Equity vol overlay (90d annualized)", "lower better", 0.30,
                   ((0.20, 88), (0.35, 70), (0.50, 52), (0.70, 34), (1.00, 15))),
        )),
        "F4": Factor("F4", "Business-mix / commodity exposure", 0.25, True, ()),
        "F5": Factor("F5", "Event / news", 0.15, False, ()),
    },
    bands=(
        BandSpec("Strong", 80, "Full credit lines; standard terms."),
        BandSpec("Stable", 65, "Standard terms; routine monitoring."),
        BandSpec("Watch", 50, "Tighten terms or request collateral; review quarterly."),
        BandSpec("Stressed", 35, "Cap or reduce exposure; require collateral."),
        BandSpec("Distressed", 0, "Exit / no new exposure; escalate."),
    ),
    # Health anchors (higher = more credit-insulated). F4 carries structural business-mix
    # signal only; name-specific financial nuance belongs in F1/F2/F3. The regulated anchor
    # counterbalances F2's cash penalty for rate-based utilities at the composite level.
    taxonomy=(
        Bucket("regulated", 85, "Rate-based; cost recovery insulates earnings from prices."),
        Bucket("mostly_regulated", 72, "Regulated core with a modest merchant/retail sleeve."),
        Bucket("fee_based_midstream", 65, "Take-or-pay / fee-based pipelines; some spread & volume risk."),
        Bucket("contracted_gen", 58, "Generation largely under PPAs; contracted cash flows."),
        Bucket("merchant_ipp", 45, "Earnings swing directly with power prices."),
        Bucket("marketer_retail", 35, "Pure commodity, load, and collateral risk."),
    ),
    missing_data="redistribute",
    staleness_days=400,
    disclaimer=("Decision-support, not a credit rating. Transparent public-data methodology; "
                "outputs are explainable and intended for human review."),
    f5_base=70.0,
    f5_context=(
        # Rating actions must name an agency or say "credit rating" outright. A bare
        # "rating" is not enough: equity research publishes "(Rating Upgrade)" constantly,
        # meaning a share recommendation, which carries no credit information at all.
        ("upgrade", ("moody", "s&p", "standard & poor", "fitch", "credit rating",
                     "credit ratings", "investment grade")),
        ("downgrade", ("moody", "s&p", "standard & poor", "fitch", "credit rating",
                       "credit ratings", "investment grade", "junk")),
        ("positive outlook", ("moody", "s&p", "fitch", "credit rating", "credit ratings")),
        ("default", ("debt", "bond", "notes", "loan", "payment", "credit", "obligation")),
        ("investigation", ("sec", "ferc", "doj", "attorney general", "regulator",
                           "subpoena", "probe", "accounting", "fraud")),
        ("refinancing", ("debt", "notes", "bond", "loan", "credit facility", "revolver")),
    ),
    f5_exclusions=(
        # An outage counts only when it happened and was unplanned. Two traps: routine
        # maintenance, and headlines about outages being *avoided* — reliability news reads
        # word-for-word like failure news to a keyword matcher.
        ("outage", ("planned", "scheduled", "refueling", "refuelling", "maintenance",
                    "routine", "seasonal",
                    "avoid", "prevent", "restore", "reduce", "fewer", "self-healing",
                    "resilience", "preparedness")),
        ("upgrade", ("grid", "transmission", "substation", "software", "system", "network",
                     "infrastructure", "capex", "equipment", "facility", "turbine", "meter",
                     "seeking alpha", "motley fool", "zacks", "price target", "valuation")),
        ("downgrade", ("grid", "software", "system", "network", "equipment",
                       "seeking alpha", "motley fool", "zacks", "price target", "valuation")),
        ("default", ("default settings", "by default")),
    ),
    f5_events=(
        ("downgrade", -15.0),
        ("covenant breach", -30.0),
        ("going concern", -30.0),
        ("default", -35.0),
        ("bankruptcy", -40.0),
        ("outage", -10.0),
        ("litigation", -10.0),
        ("investigation", -12.0),
        ("regulatory penalty", -12.0),
        ("dividend cut", -10.0),
        ("refinancing", 8.0),
        ("liquidity upsize", 8.0),
        ("upgrade", 6.0),
        ("positive outlook", 6.0),
    ),
)
