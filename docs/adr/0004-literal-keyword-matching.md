# 0004. Literal keyword matching, no user-built regular expressions

- Status: Accepted (decided 2026-12-06)
- Records: [V2_DESIGN section 2](../V2_DESIGN.md#2-approach) (guiding rules) and [section 3.5](../V2_DESIGN.md#35-wordlist-rules-per-source-decided-2026-12-06)

## Context

Users type keywords that are matched against untrusted feed text. Compiling user input
into regular expressions would expose the instance to Regular expression Denial of
Service (ReDoS).

## Decision

Matching is literal. Terms have two modes, `word` and `contains`, and a weight. Text
and terms are normalized once (NFKC plus case folding). Lists are self-contained: a
list matches when one of its include terms matches and none of its own exclude terms
does.

## Consequences

- ReDoS from user input is not possible.
- No pattern language; users cannot express arbitrary patterns.
- Single-pass multi-term matching (Aho-Corasick) is a possible later optimization if
  matching dominates poll time (section 5).
- Matching differs slightly from v1 (normalization, text extracted from HTML); the
  staging trial measures it (section 8).
