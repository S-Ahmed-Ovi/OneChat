"""Phase 2: calibrated confidence-gate thresholds per embedding profile.

Cosine distributions differ by embedding model, so the gate thresholds belong to the profile. NULL means
"not calibrated yet" and the gate uses its conservative defaults (onechat/rag/gate.py: UNCALIBRATED).
"""

UPGRADE = r"""
ALTER TABLE embedding_profiles
  ADD COLUMN gate_tau_low  real,
  ADD COLUMN gate_tau_high real,
  ADD COLUMN gate_calibrated_at timestamptz,
  ADD COLUMN gate_report jsonb,
  ADD CONSTRAINT embedding_profiles_gate_pair CHECK (
    (gate_tau_low IS NULL AND gate_tau_high IS NULL)
    OR (gate_tau_low IS NOT NULL AND gate_tau_high IS NOT NULL
        AND gate_tau_low BETWEEN -1 AND 1 AND gate_tau_high BETWEEN -1 AND 1 AND gate_tau_low <= gate_tau_high));
"""

DOWNGRADE = r"""
ALTER TABLE embedding_profiles
  DROP CONSTRAINT embedding_profiles_gate_pair,
  DROP COLUMN gate_report,
  DROP COLUMN gate_calibrated_at,
  DROP COLUMN gate_tau_high,
  DROP COLUMN gate_tau_low;
"""
