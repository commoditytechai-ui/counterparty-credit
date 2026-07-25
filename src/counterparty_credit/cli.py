"""Counterparty Credit CLI — score one real name from the command line.

    python -m counterparty_credit.cli "NextEra Energy"
    python -m counterparty_credit.cli DUK
    SEC_USER_AGENT="you you@example.com" python -m counterparty_credit.cli VST

Requires network access to sec.gov. This is the convenient way to run the live b6 check.
"""

from __future__ import annotations

import sys

from counterparty_credit.score import ResolutionError, health_for


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print('usage: python -m counterparty_credit.cli "<company name or ticker>"')
        return 2
    query = " ".join(argv)

    try:
        hr = health_for(query)
    except ResolutionError as e:
        print(f"× {e}")
        return 1
    except Exception as e:  # network / data
        print(f"× lookup failed ({type(e).__name__}): {e}")
        print("  (need access to sec.gov; set SEC_USER_AGENT with your contact email)")
        return 1

    print(f"\n{hr.resolved_name}" + (f"  [{hr.ticker}]" if hr.ticker else ""))
    print(f"  {hr.score}/100  ·  {hr.band.value}   (as of {hr.as_of}, {hr.methodology_version})")
    print("  " + "-" * 56)
    for f in hr.factors:
        print(f"  {f.id}  {f.name}: {f.score}/100  (weight {f.weight:.0%})")
        print(f"      {f.value}")
        print(f"      src: {f.source}")
        if f.note:
            print(f"      {f.note}")
    print(f"\n  {hr.summary}\n")
    print(f"  {hr.disclaimer}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
