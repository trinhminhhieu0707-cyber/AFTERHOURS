ALTER TABLE letter_messages ADD COLUMN read_at timestamptz;
ALTER TABLE letter_threads  ADD COLUMN expires_at timestamptz;  -- pending: +7 ngày; active: thư cuối + 30 ngày
ALTER TABLE similar_impressions ADD COLUMN feedback text CHECK (feedback IN ('relevant', 'not_relevant'));
CREATE INDEX idx_impr_user_rec ON similar_impressions (user_id, recommended_post_id);  -- quy tắc truy cập 3

CREATE TABLE idempotency_keys (
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  endpoint text NOT NULL,
  key text NOT NULL,
  status_code smallint NOT NULL,
  response_json jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, endpoint, key)
);

CREATE TABLE rate_limits (
  bucket text NOT NULL,
  window_start timestamptz NOT NULL,
  count integer NOT NULL DEFAULT 0,
  PRIMARY KEY (bucket, window_start)
);
