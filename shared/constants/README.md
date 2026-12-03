# Shared Reason Codes

Canonical 34 `UPPER_SNAKE_CASE` halt/abort reason codes and 13 categories (`docs/RULES.md` Section 2).

## Imports
- Python: `from shared.constants import ReasonCode, ReasonCategory, REASON_CATEGORIES`
- TypeScript: `import { ReasonCode, ReasonCategory, REASON_CATEGORIES } from "@/shared/constants/reason_codes";`

## Adding a New Code
1. Add the code and category to `docs/RULES.md` Section 2 first.
2. Add it to `ReasonCode` and `REASON_CATEGORIES` in `reason_codes.py`, then mirror in `reason_codes.ts`.
3. Update the count/category unit tests in `shared/constants/tests/test_reason_codes.py`.

**Rule:** Do not import this module from strategy/gate/risk code to DEFINE strings — only to COMPARE against known codes.
