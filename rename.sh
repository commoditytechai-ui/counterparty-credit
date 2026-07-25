#!/bin/bash
# Rename Tenor -> Counterparty Credit.
#
#   distribution (PyPI) : counterparty-credit
#   import package      : counterparty_credit
#   methodology version : ccr-ref-1.3
#   env vars            : TENOR_METHODOLOGY -> CCR_METHODOLOGY
#                         TENOR_UNIVERSE    -> CCR_UNIVERSE
#
# The local folder stays ~/Downloads/tenor on purpose. The venv bakes absolute
# paths into its scripts, so renaming the folder breaks it and forces a rebuild.
# The folder name is private; the GitHub repo name is what's public.
#
# Run from the repo root:  bash rename.sh

set -e
cd "$(dirname "$0")"

if [ ! -d "src/tenor" ]; then
  echo "ERROR: src/tenor not found. Run this from the repo root."
  exit 1
fi

BK=~/Downloads/pre-rename-$(date +%m%d-%H%M)
echo "1. Backing up to $BK"
mkdir -p "$BK"
cp -R src docs pyproject.toml "$BK" 2>/dev/null || cp -R src pyproject.toml "$BK"

echo "2. Moving src/tenor -> src/counterparty_credit"
if [ -d .git ]; then git mv src/tenor src/counterparty_credit; else mv src/tenor src/counterparty_credit; fi

echo "3. Rewriting references"
FILES=$(find . \( -name .venv -o -name .git -o -name __pycache__ -o -name '*.egg-info' \) -prune -o \
        -type f \( -name '*.py' -o -name '*.toml' -o -name '*.md' -o -name '*.json' -o -name '*.cfg' -o -name '*.txt' \) -print)

for f in $FILES; do
  # Order matters: the compound tokens go first, or the generic rule eats them.
  sed -i '' \
    -e 's|src/tenor/|src/counterparty_credit/|g' \
    -e 's|src/tenor\b|src/counterparty_credit|g' \
    -e 's/tenor-ref-/ccr-ref-/g' \
    -e 's/TENOR_METHODOLOGY/CCR_METHODOLOGY/g' \
    -e 's/TENOR_UNIVERSE/CCR_UNIVERSE/g' \
    -e 's/from tenor\./from counterparty_credit./g' \
    -e 's/import tenor\b/import counterparty_credit/g' \
    -e 's/tenor\.cli/counterparty_credit.cli/g' \
    -e 's/tenor\.server/counterparty_credit.server/g' \
    -e 's/tenor\.schema/counterparty_credit.schema/g' \
    -e 's/tenor\.score/counterparty_credit.score/g' \
    -e 's/tenor\.scoring/counterparty_credit.scoring/g' \
    -e 's/tenor\.market/counterparty_credit.market/g' \
    -e 's/tenor\.news/counterparty_credit.news/g' \
    -e 's/tenor\.edgar/counterparty_credit.edgar/g' \
    -e 's/tenor\.ratios/counterparty_credit.ratios/g' \
    -e 's/tenor\.resolve/counterparty_credit.resolve/g' \
    -e 's/tenor\.methodology/counterparty_credit.methodology/g' \
    -e 's/tenor\.f4/counterparty_credit.f4/g' \
    -e 's/tenor\.dtd/counterparty_credit.dtd/g' \
    -e 's/"tenor"/"counterparty-credit"/g' \
    -e 's/Tenor/Counterparty Credit/g' \
    "$f"
done

echo "4. pyproject distribution name"
sed -i '' -e 's/^name = "tenor"/name = "counterparty-credit"/' \
          -e 's/^name = "Tenor"/name = "counterparty-credit"/' pyproject.toml

echo "5. Remaining lowercase 'tenor' for manual review:"
grep -rn --exclude-dir=.venv --exclude-dir=.git --exclude-dir=__pycache__ \
     -w tenor . 2>/dev/null | head -20 || echo "   none"

echo
echo "DONE. Next:"
echo "   pip uninstall -y tenor"
echo "   pip install -e ."
echo "   python3 -m counterparty_credit.cli \"Duke Energy\""
