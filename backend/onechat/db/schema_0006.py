"""Phase 5: per-message numbers for tenant analytics, and an index for widget-key lookup by public key.

messages gains latency_ms (request to final event), first_token_ms (to the first answer text), tokens and cost of
the live LLM call (0 for cache hits). Analytics read these instead of joining usage_events.
"""

UPGRADE = r"""
ALTER TABLE messages
  ADD COLUMN latency_ms int CHECK (latency_ms IS NULL OR latency_ms >= 0),
  ADD COLUMN first_token_ms int CHECK (first_token_ms IS NULL OR first_token_ms >= 0),
  ADD COLUMN tokens_in int NOT NULL DEFAULT 0,
  ADD COLUMN tokens_out int NOT NULL DEFAULT 0,
  ADD COLUMN cost_micros bigint NOT NULL DEFAULT 0,
  ADD COLUMN channel text CHECK (channel IS NULL OR channel IN ('widget','playground'));
CREATE INDEX messages_tenant_channel_created ON messages (tenant_id, channel, created_at DESC) WHERE role = 'assistant';
"""

DOWNGRADE = r"""
DROP INDEX messages_tenant_channel_created;
ALTER TABLE messages DROP COLUMN channel, DROP COLUMN cost_micros, DROP COLUMN tokens_out, DROP COLUMN tokens_in,
  DROP COLUMN first_token_ms, DROP COLUMN latency_ms;
"""
