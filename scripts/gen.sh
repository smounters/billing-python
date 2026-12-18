#!/usr/bin/env bash
# Regenerates src/smounters_billing/models and api.py from smounters-apps (public API only); copies the reference vectors.
set -euo pipefail
cd "$(dirname "$0")/.."
src="${1:-../smounters-apps}"
spec="$src/apps/docs-billing/gen/openapi.json"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

uv run python scripts/prepare_schema.py "$spec" "$tmp/openapi.json"
rm -rf src/smounters_billing/models
uv run datamodel-codegen --input "$tmp/openapi.json" --input-file-type openapi \
  --output src/smounters_billing/models --output-model-type pydantic_v2.BaseModel \
  --target-python-version 3.11 --disable-timestamp --formatters ruff-format \
  --snake-case-field --allow-population-by-field-name --extra-fields ignore \
  --use-annotated --capitalise-enum-members --collapse-root-models --use-subclass-enum \
  --open-enums all --open-enum-base-class-map '{"Enum":"smounters_billing._open.OpenEnum","StrEnum":"smounters_billing._open.OpenEnum"}' \
  --strict-nullable --type-mappings string+int64=integer --type-overrides '{"Money":"smounters_billing.money.Money"}'
# Non-ASCII text comes from proto comments; escaping keeps the tree ASCII (valid in strings and comments).
find src/smounters_billing/models -name '*.py' -exec env LC_ALL=C.UTF-8 perl -CSD -pi -e \
  's/([^\x00-\x7F])/ord($1) > 0xFFFF ? sprintf("\\U%08X", ord($1)) : sprintf("\\u%04X", ord($1))/ge' {} +
uv run python scripts/gen_api.py "$tmp/openapi.json" src/smounters_billing/api.py
uv run ruff format src/smounters_billing/api.py
cp "$src/apps/docs-billing/sdk/vectors.json" tests/vectors.json
