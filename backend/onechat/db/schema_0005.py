"""Phase 4: caching.

* embedding_profiles.cache_tau_faq / cache_tau_l2 — calibrated semantic-cache thresholds per embedding model
  (NULL = the model-family default in onechat/cache/answer.py). Workspaces can only raise them (settings).
* usage_daily: cache lookups, L3 hits and saved tokens next to the existing per-layer hit counts and saved cost.
"""

UPGRADE = r"""
ALTER TABLE embedding_profiles
  ADD COLUMN cache_tau_faq real CHECK (cache_tau_faq IS NULL OR cache_tau_faq BETWEEN 0.5 AND 1),
  ADD COLUMN cache_tau_l2  real CHECK (cache_tau_l2  IS NULL OR cache_tau_l2  BETWEEN 0.5 AND 1);

ALTER TABLE usage_daily
  ADD COLUMN cache_lookups int NOT NULL DEFAULT 0,
  ADD COLUMN cache_l3 int NOT NULL DEFAULT 0,
  ADD COLUMN saved_tokens bigint NOT NULL DEFAULT 0;
"""

DOWNGRADE = r"""
ALTER TABLE usage_daily DROP COLUMN saved_tokens, DROP COLUMN cache_l3, DROP COLUMN cache_lookups;
ALTER TABLE embedding_profiles DROP COLUMN cache_tau_l2, DROP COLUMN cache_tau_faq;
"""
