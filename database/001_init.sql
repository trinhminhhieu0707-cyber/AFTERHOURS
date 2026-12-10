-- =====================================================================
-- AFTERHOURS MVP schema
-- PostgreSQL 15+ | extensions: citext, vector (pgvector)
--
-- Nguyên tắc thiết kế:
--  1. Backend là nơi quyết định quyền; DB là lớp phòng thủ cuối (constraint + trigger).
--  2. Bài ẩn danh: API công khai chỉ đọc từ view v_public_posts (không có user_id).
--  3. Mọi trạng thái là enum; chuyển trạng thái do service thực hiện (xem cuối file).
--  4. Nội dung người dùng dùng ON DELETE RESTRICT: xóa tài khoản = soft delete +
--     job ẩn danh hóa/xóa dữ liệu, không xóa cascade bừa.
-- =====================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------
-- 0. ENUMS
-- ---------------------------------------------------------------------
CREATE TYPE user_role        AS ENUM ('member', 'moderator', 'admin');
CREATE TYPE user_status      AS ENUM ('active', 'suspended', 'banned', 'deleted');
CREATE TYPE post_type        AS ENUM ('story', 'letter');
CREATE TYPE post_status      AS ENUM ('pending', 'published', 'in_review', 'rejected', 'crisis', 'removed');
CREATE TYPE risk_level       AS ENUM ('none', 'review', 'crisis');
CREATE TYPE thread_status    AS ENUM ('pending', 'active', 'declined', 'closed', 'blocked');
CREATE TYPE message_status   AS ENUM ('pending', 'scheduled', 'in_review', 'delivered', 'rejected', 'cancelled');
CREATE TYPE report_reason    AS ENUM ('spam', 'harassment', 'hate', 'self_harm', 'sexual_content',
                                      'minor_safety', 'underage_user', 'privacy_leak', 'other');
CREATE TYPE report_status    AS ENUM ('open', 'reviewing', 'actioned', 'dismissed');
CREATE TYPE case_source      AS ENUM ('user_report', 'ai_flag', 'system');
CREATE TYPE case_status      AS ENUM ('open', 'in_progress', 'resolved', 'escalated');
CREATE TYPE case_resolution  AS ENUM ('approved', 'rejected', 'removed', 'sanctioned', 'dismissed');
CREATE TYPE sanction_type    AS ENUM ('warning', 'suspension', 'ban');
CREATE TYPE ai_task_type     AS ENUM ('safety', 'topic');
CREATE TYPE job_status       AS ENUM ('queued', 'running', 'done', 'failed');
CREATE TYPE auth_token_type  AS ENUM ('email_verify', 'password_reset');

-- ---------------------------------------------------------------------
-- 1. COMMON FUNCTIONS
-- ---------------------------------------------------------------------
CREATE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------
-- 2. IDENTITY & ACCOUNT
-- ---------------------------------------------------------------------
CREATE TABLE users (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email             citext NOT NULL UNIQUE,
  password_hash     text NOT NULL,
  role              user_role   NOT NULL DEFAULT 'member',
  status            user_status NOT NULL DEFAULT 'active',
  confirmed_18_at   timestamptz NOT NULL,            -- bắt buộc: chỉ 18+
  terms_version     text        NOT NULL,
  terms_accepted_at timestamptz NOT NULL,
  email_verified_at timestamptz,
  mfa_enabled       boolean     NOT NULL DEFAULT false,  -- bắt buộc true cho moderator/admin ở tầng app
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  deleted_at        timestamptz,
  CONSTRAINT users_deleted_consistent CHECK (status <> 'deleted' OR deleted_at IS NOT NULL)
);
CREATE INDEX idx_users_status_role ON users (status, role);
CREATE TRIGGER trg_users_updated BEFORE UPDATE ON users
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE profiles (
  user_id    uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  nickname   citext NOT NULL UNIQUE,
  avatar_url text,
  bio        text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT profiles_nickname_len CHECK (char_length(nickname) BETWEEN 3 AND 30),
  CONSTRAINT profiles_bio_len      CHECK (bio IS NULL OR char_length(bio) <= 300)
);
CREATE TRIGGER trg_profiles_updated BEFORE UPDATE ON profiles
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Phiên đăng nhập (lưu hash của token, không lưu token thô)
CREATE TABLE sessions (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash   text NOT NULL UNIQUE,
  user_agent   text,
  ip_hash      text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,
  revoked_at   timestamptz
);
CREATE INDEX idx_sessions_user    ON sessions (user_id) WHERE revoked_at IS NULL;
CREATE INDEX idx_sessions_expires ON sessions (expires_at);

-- Token xác minh email / đặt lại mật khẩu (dùng một lần, có hạn)
CREATE TABLE auth_tokens (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  type       auth_token_type NOT NULL,
  token_hash text NOT NULL UNIQUE,
  expires_at timestamptz NOT NULL,
  used_at    timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_auth_tokens_user ON auth_tokens (user_id, type);

-- ---------------------------------------------------------------------
-- 3. CONTENT: TOPICS, POSTS, EMBEDDINGS
-- ---------------------------------------------------------------------
CREATE TABLE topics (
  id   smallserial PRIMARY KEY,
  slug text NOT NULL UNIQUE,
  name text NOT NULL
);

CREATE TABLE posts (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  type         post_type   NOT NULL,
  content      text        NOT NULL,
  topic_id     smallint REFERENCES topics(id),
  is_anonymous boolean     NOT NULL DEFAULT true,
  status       post_status NOT NULL DEFAULT 'pending',
  risk_level   risk_level,                          -- kết quả Safety Agent gần nhất
  published_at timestamptz,
  removed_at   timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT posts_content_len CHECK (char_length(content) BETWEEN 1 AND 10000),
  CONSTRAINT posts_published_has_ts CHECK (status <> 'published' OR published_at IS NOT NULL),
  CONSTRAINT posts_removed_has_ts   CHECK (status <> 'removed'   OR removed_at IS NOT NULL)
);
CREATE INDEX idx_posts_user       ON posts (user_id, created_at DESC);
CREATE INDEX idx_posts_published  ON posts (published_at DESC) WHERE status = 'published';
CREATE INDEX idx_posts_topic      ON posts (topic_id, published_at DESC) WHERE status = 'published';
CREATE INDEX idx_posts_needs_work ON posts (created_at) WHERE status IN ('pending', 'in_review');
CREATE TRIGGER trg_posts_updated BEFORE UPDATE ON posts
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Vector: số chiều (1024) là GIÁ TRỊ TẠM, đổi theo model chọn ở bước Embedding.
-- Đổi model = migration đổi số chiều + job embed lại toàn bộ bài.
CREATE TABLE post_embeddings (
  post_id    uuid PRIMARY KEY REFERENCES posts(id) ON DELETE CASCADE,
  model_name text NOT NULL,
  embedding  vector(1024) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_post_embeddings_hnsw ON post_embeddings
  USING hnsw (embedding vector_cosine_ops);

-- "Mình cũng vậy"
CREATE TABLE resonances (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  post_id      uuid NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  from_post_id uuid REFERENCES posts(id) ON DELETE SET NULL,  -- bài của user đã dẫn tới gợi ý này
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, post_id)
);
CREATE INDEX idx_resonances_post ON resonances (post_id);

-- Nhật ký gợi ý đã hiển thị: nguồn dữ liệu cho Precision@3 online và tỷ lệ resonance
CREATE TABLE similar_impressions (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  source_post_id      uuid NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  recommended_post_id uuid NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  rank                smallint NOT NULL CHECK (rank BETWEEN 1 AND 10),
  score               real NOT NULL,
  model_name          text NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_impr_source ON similar_impressions (source_post_id);
CREATE INDEX idx_impr_rec    ON similar_impressions (recommended_post_id);

CREATE FUNCTION trg_resonance_guard() RETURNS trigger AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM posts WHERE id = NEW.post_id AND user_id = NEW.user_id) THEN
    RAISE EXCEPTION 'cannot resonate with own post';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_resonances_guard BEFORE INSERT ON resonances
  FOR EACH ROW EXECUTE FUNCTION trg_resonance_guard();

-- ---------------------------------------------------------------------
-- 4. SAFETY: BLOCKS, REPORTS, MODERATION, SANCTIONS
-- ---------------------------------------------------------------------
CREATE TABLE blocks (
  blocker_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  blocked_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (blocker_id, blocked_id),
  CONSTRAINT blocks_not_self CHECK (blocker_id <> blocked_id)
);
CREATE INDEX idx_blocks_blocked ON blocks (blocked_id);

-- Chặn có hiệu lực hai chiều: dùng view này khi lọc gợi ý, thư, thread
CREATE VIEW blocked_pairs AS
  SELECT blocker_id AS user_a, blocked_id AS user_b FROM blocks
  UNION ALL
  SELECT blocked_id, blocker_id FROM blocks;

-- Mục tiêu báo cáo dùng 3 cột FK riêng (thay vì target_id đa hình) để giữ toàn vẹn tham chiếu
CREATE TABLE reports (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  reporter_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  target_post_id    uuid REFERENCES posts(id) ON DELETE CASCADE,
  target_message_id uuid,                                   -- FK thêm sau khi tạo letter_messages
  target_user_id    uuid REFERENCES users(id) ON DELETE CASCADE,
  reason            report_reason NOT NULL,
  detail            text,
  status            report_status NOT NULL DEFAULT 'open',
  created_at        timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT reports_one_target CHECK (num_nonnulls(target_post_id, target_message_id, target_user_id) = 1),
  CONSTRAINT reports_detail_len CHECK (detail IS NULL OR char_length(detail) <= 1000)
);
CREATE UNIQUE INDEX uq_reports_post ON reports (reporter_id, target_post_id)    WHERE target_post_id IS NOT NULL;
CREATE UNIQUE INDEX uq_reports_msg  ON reports (reporter_id, target_message_id) WHERE target_message_id IS NOT NULL;
CREATE UNIQUE INDEX uq_reports_user ON reports (reporter_id, target_user_id)    WHERE target_user_id IS NOT NULL;
CREATE INDEX idx_reports_status ON reports (status, created_at);

CREATE TABLE moderation_cases (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source            case_source NOT NULL,
  report_id         uuid REFERENCES reports(id) ON DELETE SET NULL,
  target_post_id    uuid REFERENCES posts(id) ON DELETE CASCADE,
  target_message_id uuid,                                   -- FK thêm sau
  target_user_id    uuid REFERENCES users(id) ON DELETE CASCADE,
  priority          smallint NOT NULL DEFAULT 1 CHECK (priority BETWEEN 0 AND 3),  -- 3 = khẩn
  status            case_status NOT NULL DEFAULT 'open',
  assigned_to       uuid REFERENCES users(id),
  resolution        case_resolution,
  resolution_note   text,
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  resolved_at       timestamptz,
  CONSTRAINT cases_one_target CHECK (num_nonnulls(target_post_id, target_message_id, target_user_id) = 1),
  CONSTRAINT cases_resolved_consistent CHECK (
    (status = 'resolved') = (resolution IS NOT NULL AND resolved_at IS NOT NULL)
  )
);
CREATE INDEX idx_cases_queue ON moderation_cases (priority DESC, created_at)
  WHERE status IN ('open', 'in_progress', 'escalated');
CREATE INDEX idx_cases_assignee ON moderation_cases (assigned_to) WHERE status = 'in_progress';
CREATE TRIGGER trg_cases_updated BEFORE UPDATE ON moderation_cases
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE user_sanctions (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  type       sanction_type NOT NULL,
  reason     text NOT NULL,
  case_id    uuid REFERENCES moderation_cases(id) ON DELETE SET NULL,
  created_by uuid NOT NULL REFERENCES users(id),
  starts_at  timestamptz NOT NULL DEFAULT now(),
  ends_at    timestamptz,                            -- NULL = vô thời hạn (ban)
  CONSTRAINT sanctions_period CHECK (ends_at IS NULL OR ends_at > starts_at)
);
CREATE INDEX idx_sanctions_user ON user_sanctions (user_id, starts_at DESC);

-- Kết quả AI (Safety / phân loại chủ đề): giữ để audit, đánh giá và tái hiện
CREATE TABLE ai_results (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  task_type         ai_task_type NOT NULL,
  target_post_id    uuid REFERENCES posts(id) ON DELETE CASCADE,
  target_message_id uuid,                                   -- FK thêm sau
  model_name        text NOT NULL,
  prompt_version    text NOT NULL,
  risk_level        risk_level,                             -- chỉ dùng cho task 'safety'
  result_json       jsonb NOT NULL,
  parse_ok          boolean NOT NULL DEFAULT true,          -- false = lỗi parse -> policy mặc định 'review'
  latency_ms        integer,
  created_at        timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ai_results_one_target CHECK (num_nonnulls(target_post_id, target_message_id) = 1)
);
CREATE INDEX idx_ai_results_post ON ai_results (target_post_id, task_type, created_at DESC);
CREATE INDEX idx_ai_results_risk ON ai_results (risk_level, created_at DESC) WHERE task_type = 'safety';

-- ---------------------------------------------------------------------
-- 5. LETTER THREADS (thư qua lại có độ trễ)
-- ---------------------------------------------------------------------
-- 1 thread = 1 người đọc (initiator) viết thư hồi đáp cho tác giả (author) của 1 bài.
-- Thread 'pending' cho tới khi tác giả chấp nhận; chỉ initiator được gửi thư số 1.
CREATE TABLE letter_threads (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  post_id      uuid NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  initiator_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  author_id    uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,  -- phải trùng posts.user_id (trigger)
  status       thread_status NOT NULL DEFAULT 'pending',
  max_letters  smallint NOT NULL DEFAULT 6 CHECK (max_letters BETWEEN 2 AND 20),
  closed_by    uuid REFERENCES users(id),
  accepted_at  timestamptz,
  closed_at    timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (post_id, initiator_id),
  CONSTRAINT threads_not_self CHECK (initiator_id <> author_id)
);
CREATE INDEX idx_threads_author    ON letter_threads (author_id, status);
CREATE INDEX idx_threads_initiator ON letter_threads (initiator_id, status);
CREATE TRIGGER trg_threads_updated BEFORE UPDATE ON letter_threads
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

CREATE TABLE letter_messages (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  thread_id    uuid NOT NULL REFERENCES letter_threads(id) ON DELETE CASCADE,
  sender_id    uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  seq          smallint NOT NULL CHECK (seq >= 1),
  content      text NOT NULL,
  status       message_status NOT NULL DEFAULT 'pending',
  risk_level   risk_level,
  deliver_at   timestamptz NOT NULL,                 -- = created_at + độ trễ cấu hình
  delivered_at timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (thread_id, seq),
  CONSTRAINT messages_content_len CHECK (char_length(content) BETWEEN 1 AND 5000),
  CONSTRAINT messages_delivered_ts CHECK ((status = 'delivered') = (delivered_at IS NOT NULL))
);
-- Worker giao thư: quét thư đã qua kiểm tra và đến giờ
CREATE INDEX idx_messages_due ON letter_messages (deliver_at) WHERE status = 'scheduled';
CREATE INDEX idx_messages_thread ON letter_messages (thread_id, seq);
-- Mỗi người chỉ có 1 thư "đang chờ" trong một thread (chống spam liên tiếp)
CREATE UNIQUE INDEX uq_messages_one_inflight ON letter_messages (thread_id, sender_id)
  WHERE status IN ('pending', 'scheduled', 'in_review');

-- FK còn thiếu cho các bảng tham chiếu letter_messages
ALTER TABLE reports          ADD CONSTRAINT fk_reports_message
  FOREIGN KEY (target_message_id) REFERENCES letter_messages(id) ON DELETE CASCADE;
ALTER TABLE moderation_cases ADD CONSTRAINT fk_cases_message
  FOREIGN KEY (target_message_id) REFERENCES letter_messages(id) ON DELETE CASCADE;
ALTER TABLE ai_results       ADD CONSTRAINT fk_ai_results_message
  FOREIGN KEY (target_message_id) REFERENCES letter_messages(id) ON DELETE CASCADE;

CREATE FUNCTION trg_thread_guard() RETURNS trigger AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM posts WHERE id = NEW.post_id AND user_id = NEW.author_id) THEN
    RAISE EXCEPTION 'thread author must be the post author';
  END IF;
  IF EXISTS (SELECT 1 FROM blocked_pairs WHERE user_a = NEW.initiator_id AND user_b = NEW.author_id) THEN
    RAISE EXCEPTION 'users are blocked';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_threads_guard BEFORE INSERT ON letter_threads
  FOR EACH ROW EXECUTE FUNCTION trg_thread_guard();

CREATE FUNCTION trg_message_guard() RETURNS trigger AS $$
DECLARE t letter_threads%ROWTYPE;
BEGIN
  SELECT * INTO t FROM letter_threads WHERE id = NEW.thread_id;
  IF NEW.sender_id NOT IN (t.initiator_id, t.author_id) THEN
    RAISE EXCEPTION 'sender is not a thread participant';
  END IF;
  IF t.status NOT IN ('pending', 'active') THEN
    RAISE EXCEPTION 'thread is not open (status=%)', t.status;
  END IF;
  IF t.status = 'pending' AND (NEW.sender_id <> t.initiator_id OR NEW.seq <> 1) THEN
    RAISE EXCEPTION 'pending thread only allows the first letter from the initiator';
  END IF;
  IF NEW.seq > t.max_letters THEN
    RAISE EXCEPTION 'thread letter limit reached';
  END IF;
  IF EXISTS (SELECT 1 FROM blocked_pairs WHERE user_a = t.initiator_id AND user_b = t.author_id) THEN
    RAISE EXCEPTION 'users are blocked';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_messages_guard BEFORE INSERT ON letter_messages
  FOR EACH ROW EXECUTE FUNCTION trg_message_guard();

-- ---------------------------------------------------------------------
-- 6. JOBS, AUDIT, EVENTS
-- ---------------------------------------------------------------------
-- Hàng đợi nền: worker dùng SELECT ... FOR UPDATE SKIP LOCKED
CREATE TABLE jobs (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  type            text NOT NULL,                       -- vd: safety_check, embed_post, deliver_letters
  payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
  status          job_status NOT NULL DEFAULT 'queued',
  run_at          timestamptz NOT NULL DEFAULT now(),
  attempts        smallint NOT NULL DEFAULT 0,
  max_attempts    smallint NOT NULL DEFAULT 5,
  last_error      text,
  locked_at       timestamptz,
  locked_by       text,
  idempotency_key text UNIQUE,                         -- chống tạo job trùng (vd: embed_post:<post_id>)
  created_at      timestamptz NOT NULL DEFAULT now(),
  finished_at     timestamptz
);
CREATE INDEX idx_jobs_due ON jobs (run_at) WHERE status = 'queued';

-- Nhật ký truy cập/hành động nhạy cảm; chỉ thêm, không sửa/xóa
CREATE TABLE audit_logs (
  id            bigserial PRIMARY KEY,
  actor_id      uuid REFERENCES users(id),             -- NULL = hệ thống
  action        text NOT NULL,                         -- vd: mod.view_content, mod.resolve_case, admin.suspend_user
  resource_type text NOT NULL,
  resource_id   uuid,
  metadata      jsonb NOT NULL DEFAULT '{}'::jsonb,
  ip_hash       text,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_actor    ON audit_logs (actor_id, created_at DESC);
CREATE INDEX idx_audit_resource ON audit_logs (resource_type, resource_id, created_at DESC);

CREATE FUNCTION trg_audit_immutable() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'audit_logs is append-only';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_audit_no_update BEFORE UPDATE OR DELETE ON audit_logs
  FOR EACH ROW EXECUTE FUNCTION trg_audit_immutable();

-- Sự kiện sản phẩm để đo online (story_created, similar_shown, resonance_clicked, letter_sent...)
CREATE TABLE events (
  id         bigserial PRIMARY KEY,
  user_id    uuid REFERENCES users(id) ON DELETE SET NULL,
  event_type text NOT NULL,
  payload    jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_events_type ON events (event_type, created_at);
CREATE INDEX idx_events_user ON events (user_id, created_at);

-- ---------------------------------------------------------------------
-- 7. VIEW ĐỌC CÔNG KHAI (bài ẩn danh không lộ user_id/nickname)
-- ---------------------------------------------------------------------
-- API công khai CHỈ đọc bài qua view này. Không có user_id; tác giả ẩn danh -> NULL.
CREATE VIEW v_public_posts AS
SELECT p.id,
       p.type,
       p.content,
       p.topic_id,
       p.published_at,
       p.is_anonymous,
       CASE WHEN p.is_anonymous THEN NULL ELSE pr.nickname   END AS author_nickname,
       CASE WHEN p.is_anonymous THEN NULL ELSE pr.avatar_url END AS author_avatar_url
FROM posts p
JOIN users u     ON u.id = p.user_id AND u.status = 'active'
JOIN profiles pr ON pr.user_id = p.user_id
WHERE p.status = 'published';

-- ---------------------------------------------------------------------
-- 8. SEED
-- ---------------------------------------------------------------------
INSERT INTO topics (slug, name) VALUES
  ('new-beginnings', 'Bắt đầu lại'),
  ('loneliness',     'Cô đơn'),
  ('family',         'Gia đình'),
  ('love',           'Tình cảm'),
  ('loss',           'Mất mát'),
  ('apology',        'Lời xin lỗi'),
  ('gratitude',      'Lời cảm ơn'),
  ('study-work',     'Học tập & công việc'),
  ('self-growth',    'Trưởng thành'),
  ('other',          'Khác');

COMMIT;

-- =====================================================================
-- PHỤ LỤC A: Máy trạng thái (service thực hiện, test phải bao phủ)
-- =====================================================================
-- posts.status:
--   pending   -> published | in_review | rejected | crisis   (sau Safety Agent + Policy)
--   in_review -> published | rejected | removed              (moderator quyết)
--   published -> removed                                     (báo cáo/vi phạm, hoặc tác giả xóa)
--   crisis    -> in_review | removed                         (người duyệt xem lại)
--   rejected, removed: trạng thái cuối
--
-- letter_threads.status:
--   pending -> active (author accept) | declined (author decline) | blocked | closed
--   active  -> closed (một bên dừng) | blocked (một bên chặn)
--   Khi chuyển sang closed/blocked/declined: mọi letter_messages còn
--   pending/scheduled/in_review của thread -> cancelled.
--
-- letter_messages.status:
--   pending   -> scheduled (Safety none) | in_review (review) | rejected (crisis/vi phạm)
--   in_review -> scheduled | rejected
--   scheduled -> delivered (worker, khi now() >= deliver_at) | cancelled
--
-- =====================================================================
-- PHỤ LỤC B: Truy vấn gợi ý tương đồng (mẫu cho bước Embedding)
-- =====================================================================
-- SELECT p.id, 1 - (e.embedding <=> :query_vec) AS score
-- FROM post_embeddings e
-- JOIN posts p ON p.id = e.post_id
-- JOIN users u ON u.id = p.user_id AND u.status = 'active'
-- WHERE p.status = 'published'
--   AND p.user_id <> :me
--   AND NOT EXISTS (SELECT 1 FROM blocked_pairs b WHERE b.user_a = :me AND b.user_b = p.user_id)
--   AND 1 - (e.embedding <=> :query_vec) >= :threshold
-- ORDER BY e.embedding <=> :query_vec
-- LIMIT 3;
-- Lưu ý: HNSW + bộ lọc có thể trả ít kết quả hơn mong đợi. Tăng hnsw.ef_search
-- hoặc bật iterative scan (pgvector >= 0.8) nếu thiếu kết quả sau khi lọc.
