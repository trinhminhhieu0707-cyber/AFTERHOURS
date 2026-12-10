-- =====================================================================
-- AFTERHOURS Flagship "Night Post Office" Migration (006)
-- 1. Unsent Letters ("Bưu Điện Thư Thất Lạc"): posts.unsent_recipient,
--    allow_proxy_reply, is_door_anchor + unsent_pickups (Rule 3 access)
--    + letter_threads.thread_kind
-- 2. Soft Curfew & Night Check-ins ("Quán Đêm & Vé Đêm"): night_checkins
-- 3. 3 Blind Doors ("3 Cánh Cửa Trong Bóng Tối"): blind_door_sessions &
--    blind_door_answers (async matchmaking + simultaneous reveal)
-- =====================================================================

BEGIN;

ALTER TABLE posts
  ADD COLUMN unsent_recipient text CHECK (
    unsent_recipient IS NULL OR unsent_recipient IN (
      'ex_lover',
      'parents',
      'past_self',
      'lost_friend',
      'departed',
      'unspoken_sorry',
      'unspoken_thanks',
      'someone_far'
    )
  ),
  ADD COLUMN allow_proxy_reply boolean NOT NULL DEFAULT false,
  ADD COLUMN is_door_anchor    boolean NOT NULL DEFAULT false;

CREATE OR REPLACE VIEW v_public_posts AS
SELECT p.id,
       p.type,
       p.content,
       p.topic_id,
       p.published_at,
       p.is_anonymous,
       CASE WHEN p.is_anonymous THEN NULL ELSE pr.nickname   END AS author_nickname,
       CASE WHEN p.is_anonymous THEN NULL ELSE pr.avatar_url END AS author_avatar_url,
       p.prompt_key,
       p.unsent_recipient,
       p.allow_proxy_reply,
       p.is_door_anchor
FROM posts p
JOIN users u     ON u.id = p.user_id AND u.status = 'active'
JOIN profiles pr ON pr.user_id = p.user_id
WHERE p.status = 'published';

ALTER TABLE letter_threads
  ADD COLUMN thread_kind text NOT NULL DEFAULT 'standard'
  CHECK (thread_kind IN ('standard', 'unsent_proxy', 'blind_doors'));

CREATE TABLE unsent_pickups (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  post_id    uuid NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  picked_on  date NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, post_id)
);
CREATE INDEX idx_unsent_pickups_user_day  ON unsent_pickups (user_id, picked_on);
CREATE INDEX idx_unsent_pickups_user_post ON unsent_pickups (user_id, post_id);

CREATE TABLE night_checkins (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  night_date      date NOT NULL,
  mood            text NOT NULL CHECK (
    mood IN ('sleepless', 'adrift', 'overwhelmed', 'nostalgic', 'quiet_hope', 'need_listener')
  ),
  warmth_received integer NOT NULL DEFAULT 0 CHECK (warmth_received >= 0),
  checked_in_at   timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, night_date)
);
CREATE INDEX idx_night_checkins_date ON night_checkins (night_date, updated_at DESC);

CREATE TABLE blind_door_sessions (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  mood_tag            text NOT NULL CHECK (
    mood_tag IN ('sleepless', 'adrift', 'overwhelmed', 'nostalgic', 'quiet_hope', 'need_listener')
  ),
  prompt_set_key      text NOT NULL,
  user_a              uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  user_b              uuid REFERENCES users(id) ON DELETE CASCADE,
  status              text NOT NULL DEFAULT 'waiting_match' CHECK (
    status IN ('waiting_match', 'active', 'completed', 'converted', 'closed', 'blocked', 'expired')
  ),
  current_round       smallint NOT NULL DEFAULT 1 CHECK (current_round BETWEEN 1 AND 3),
  a_want_continue     boolean NOT NULL DEFAULT false,
  b_want_continue     boolean NOT NULL DEFAULT false,
  converted_thread_id uuid REFERENCES letter_threads(id) ON DELETE SET NULL,
  expires_at          timestamptz NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT blind_doors_not_self CHECK (user_b IS NULL OR user_a <> user_b)
);
CREATE INDEX idx_blind_doors_waiting ON blind_door_sessions (mood_tag, created_at ASC)
  WHERE status = 'waiting_match';
CREATE INDEX idx_blind_doors_user_a ON blind_door_sessions (user_a, updated_at DESC);
CREATE INDEX idx_blind_doors_user_b ON blind_door_sessions (user_b, updated_at DESC)
  WHERE user_b IS NOT NULL;

CREATE TABLE blind_door_answers (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  session_id uuid NOT NULL REFERENCES blind_door_sessions(id) ON DELETE CASCADE,
  round_no   smallint NOT NULL CHECK (round_no BETWEEN 1 AND 3),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  content    text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 1500),
  status     text NOT NULL DEFAULT 'published' CHECK (status IN ('published', 'removed')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (session_id, round_no, user_id)
);
CREATE INDEX idx_blind_door_answers_session ON blind_door_answers (session_id, round_no);

COMMIT;

