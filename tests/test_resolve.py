"""Offline tests for the entity resolver (b1).

These exercise the *matching logic* against an in-memory fixture — no network. CIK values
here are illustrative placeholders; live resolution against SEC's real file fills in true
CIKs on your machine. Tickers and titles are real public names (low-risk, just for matching).

Run: python -m tests.test_resolve
"""

from __future__ import annotations

from counterparty_credit.resolve import EntityResolver, _normalize

# SEC-shaped rows. cik_str values are placeholders for the logic test.
FIXTURE = [
    {"cik_str": 1000001, "ticker": "NEE", "title": "NextEra Energy Inc."},
    {"cik_str": 1000002, "ticker": "DUK", "title": "Duke Energy Corp"},
    {"cik_str": 1000003, "ticker": "SO", "title": "Southern Co"},
    {"cik_str": 1000004, "ticker": "VST", "title": "Vistra Corp."},
    {"cik_str": 1000005, "ticker": "NRG", "title": "NRG Energy, Inc."},
    {"cik_str": 1000006, "ticker": "CEG", "title": "Constellation Energy Corporation"},
    {"cik_str": 1000007, "ticker": "AAPL", "title": "Apple Inc."},
]


def _r() -> EntityResolver:
    return EntityResolver(FIXTURE)


def test_cik_is_zero_padded_to_ten():
    ent = _r().resolve("NEE")
    assert ent is not None and ent.cik == "0001000001" and len(ent.cik) == 10


def test_exact_ticker():
    assert _r().resolve("vst").ticker == "VST"          # case-insensitive
    assert _r().resolve("NRG").title.startswith("NRG")


def test_exact_name_with_suffix_stripped():
    # "Inc." / "Corp" / punctuation should not matter.
    assert _r().resolve("NextEra Energy Inc").ticker == "NEE"
    assert _r().resolve("nextera energy").ticker == "NEE"


def test_partial_name_containment():
    assert _r().resolve("duke").ticker == "DUK"
    assert _r().resolve("constellation").ticker == "CEG"


def test_fuzzy_typo():
    assert _r().resolve("nexterra energy").ticker == "NEE"   # doubled r typo


def test_unresolvable_returns_none():
    assert _r().resolve("zzzz nonexistent holdings") is None
    assert _r().resolve("") is None


def test_normalize():
    assert _normalize("NextEra Energy, Inc.") == "nextera energy"
    assert _normalize("The Southern Company") == "southern"


def _main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"  ok  {t.__name__}")
    print(f"\n{len(tests)} resolver tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
