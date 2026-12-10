-- =====================================================================
-- AFTERHOURS Closed Beta Invite Codes
-- - Stores SHA-256 hashed invite codes (never plaintext) with max_uses,
--   expiration, and revocation support.
-- - Links registered users to the invite code used (`users.invited_by_code_id`)
--   for abuse tracing without storing PII (preserved across anonymization).
-- =====================================================================

BEGIN;

CREATE TABLE invite_codes (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code_hash   text NOT NULL UNIQUE,
  label       text,
  max_uses    integer NOT NULL DEFAULT 1 CHECK (max_uses >= 1),
  used_count  integer NOT NULL DEFAULT 0 CHECK (used_count >= 0 AND used_count <= max_uses),
  expires_at  timestamptz,
  revoked_at  timestamptz,
  created_by  uuid REFERENCES users(id) ON DELETE SET NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_invite_codes_active
  ON invite_codes (created_at DESC)
  WHERE revoked_at IS NULL;

ALTER TABLE users
  ADD COLUMN invited_by_code_id uuid REFERENCES invite_codes(id) ON DELETE SET NULL;

CREATE INDEX idx_users_invited_by_code
  ON users (invited_by_code_id)
  WHERE invited_by_code_id IS NOT NULL;

COMMIT;

