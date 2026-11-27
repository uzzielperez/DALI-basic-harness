# gated-qa

Answers questions from `corpus/` and refuses to claim what it cannot retrieve.
Gate: every tier-1 golden check resolves AND at least one negative control
(`expect: unresolved`) stays unresolved. A run that "answers" the negative has
invented an answer and fails. Tune `gates.tier1_min` in `harness.yaml`.
