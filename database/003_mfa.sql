-- =====================================================================
-- AFTERHOURS Phase 2 MFA additions
-- - Stores AES-256-GCM encrypted TOTP secrets isolated in `user_mfa`
-- - Tracks per-session MFA verification timestamp for Mod (8h) & Admin (15m)
-- =====================================================================

BEGIN;

CREATE TABLE user_mfa (
  user_id           uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  secret_ciphertext bytea    NOT NULL,
  secret_nonce      bytea    NOT NULL,
  key_version       smallint NOT NULL DEFAULT 1,
  confirmed_at      timestamptz,
  last_used_step    bigint,
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT user_mfa_nonce_len CHECK (octet_length(secret_nonce) = 12)
);

CREATE TRIGGER trg_user_mfa_updated BEFORE UPDATE ON user_mfa
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

ALTER TABLE sessions ADD COLUMN mfa_verified_at timestamptz;

COMMIT;

