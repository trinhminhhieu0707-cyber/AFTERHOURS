-- =====================================================================
-- AFTERHOURS Experience Enhancements (005)
-- 1. Nightly prompt attribution on `posts.prompt_key` + `v_public_posts`
-- 2. Three nuanced resonance moods (`resonances.kind`)
-- 3. Mutual +6 letter thread extension consent flags on `letter_threads`
-- 4. `daily_bottles`: 1/day curated discovery granting Rule 3 post access
-- 5. `time_capsules`: private sealed letters to future self (7/30/90 days)
-- =====================================================================

BEGIN;

ALTER TABLE posts
  ADD COLUMN prompt_key text CHECK (prompt_key IS NULL OR char_length(prompt_key) <= 64);

CREATE OR REPLACE VIEW v_public_posts AS
SELECT p.id,
       p.type,
       p.content,
       p.topic_id,
       p.published_at,
       p.is_anonymous,
       CASE WHEN p.is_anonymous THEN NULL ELSE pr.nickname   END AS author_nickname,
       CASE WHEN p.is_anonymous THEN NULL ELSE pr.avatar_url END AS author_avatar_url,
       p.prompt_key
FROM posts p
JOIN users u     ON u.id = p.user_id AND u.status = 'active'
JOIN profiles pr ON pr.user_id = p.user_id
WHERE p.status = 'published';

ALTER TABLE resonances
  ADD COLUMN kind text NOT NULL DEFAULT 'me_too'
  CHECK (kind IN ('me_too', 'warm_hug', 'thank_you'));

ALTER TABLE letter_threads
  ADD COLUMN initiator_extend_requested boolean NOT NULL DEFAULT false,
  ADD COLUMN author_extend_requested    boolean NOT NULL DEFAULT false;

CREATE TABLE daily_bottles (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  post_id    uuid NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  picked_on  date NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, picked_on),
  UNIQUE (user_id, post_id)
);
CREATE INDEX idx_daily_bottles_user_post ON daily_bottles (user_id, post_id);

CREATE TABLE time_capsules (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title      text CHECK (title IS NULL OR char_length(title) <= 120),
  content    text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 10000),
  delay_days smallint NOT NULL CHECK (delay_days BETWEEN 1 AND 365),
  deliver_at timestamptz NOT NULL,
  opened_at  timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_time_capsules_user ON time_capsules (user_id, deliver_at ASC);

COMMIT;

