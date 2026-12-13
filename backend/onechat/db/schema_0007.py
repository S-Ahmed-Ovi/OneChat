"""Email removed; admin-managed passwords; prompt style labels.

- email_outbox is dropped: OneChat sends no email. Approvals and password resets are handled in the console.
- users.must_change_password: set when a platform admin issues a temporary password; the user must choose a new
  password before doing anything else.
- plans.allows_custom_prompt: only plans with this flag may use free-text instructions; everyone else configures
  the assistant with labelled style options (tenant settings "style"). Enterprise is switched on.
"""

DROPPED_TABLES = ("email_outbox",)

UPGRADE = r"""
DROP TABLE email_outbox;
ALTER TABLE users ADD COLUMN must_change_password boolean NOT NULL DEFAULT false;
ALTER TABLE plans ADD COLUMN allows_custom_prompt boolean NOT NULL DEFAULT false;
UPDATE plans SET allows_custom_prompt = true WHERE code = 'enterprise';
"""

DOWNGRADE = r"""
ALTER TABLE plans DROP COLUMN allows_custom_prompt;
ALTER TABLE users DROP COLUMN must_change_password;
CREATE TABLE email_outbox (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  to_email citext NOT NULL, template text NOT NULL, locale text NOT NULL DEFAULT 'en',
  payload jsonb NOT NULL DEFAULT '{}', status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed','logged')),
  attempts int NOT NULL DEFAULT 0, last_error text,
  created_at timestamptz NOT NULL DEFAULT now(), sent_at timestamptz
);
CREATE INDEX email_outbox_pending ON email_outbox (created_at) WHERE status = 'pending';
GRANT SELECT, INSERT, UPDATE, DELETE ON email_outbox TO onechat_platform;
"""
