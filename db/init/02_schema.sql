CREATE TABLE IF NOT EXISTS departments (
  id SERIAL PRIMARY KEY,
  name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id SERIAL PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  email TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('student','faculty','researcher','admin')),
  department_id INT REFERENCES departments(id),
  full_name TEXT,
  interests_text TEXT,
  interest_tags TEXT[] DEFAULT '{}',
  links TEXT[] DEFAULT '{}',
  is_active BOOLEAN DEFAULT TRUE,
  last_login TIMESTAMPTZ,
  is_synthetic BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS papers (
  id SERIAL PRIMARY KEY,
  title TEXT NOT NULL,
  abstract TEXT,
  authors TEXT[] DEFAULT '{}',
  year INT,
  doi TEXT,
  venue TEXT,
  url TEXT,
  topics TEXT[] DEFAULT '{}',
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS papers_doi_uq ON papers(doi) WHERE doi IS NOT NULL;

CREATE TABLE IF NOT EXISTS paper_sources (
  id SERIAL PRIMARY KEY,
  paper_id INT REFERENCES papers(id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  source_id TEXT NOT NULL,
  raw_path TEXT,
  fetched_at TIMESTAMPTZ DEFAULT now(),
  UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS citations (
  citing_paper_id INT REFERENCES papers(id) ON DELETE CASCADE,
  cited_paper_id INT REFERENCES papers(id) ON DELETE CASCADE,
  PRIMARY KEY (citing_paper_id, cited_paper_id)
);

CREATE TABLE IF NOT EXISTS paper_embeddings (
  paper_id INT PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
  embedding vector(384)
);

CREATE TABLE IF NOT EXISTS saves (
  user_id INT REFERENCES users(id) ON DELETE CASCADE,
  paper_id INT REFERENCES papers(id) ON DELETE CASCADE,
  collection TEXT DEFAULT 'Unsorted',
  note TEXT,
  saved_at TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (user_id, paper_id)
);

CREATE TABLE IF NOT EXISTS posts (
  id SERIAL PRIMARY KEY,
  author_id INT REFERENCES users(id) ON DELETE CASCADE,
  parent_id INT REFERENCES posts(id) ON DELETE CASCADE,
  title TEXT,
  body TEXT NOT NULL,
  tags TEXT[] DEFAULT '{}',
  attached_paper_id INT REFERENCES papers(id),
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS upvotes (
  user_id INT REFERENCES users(id) ON DELETE CASCADE,
  post_id INT REFERENCES posts(id) ON DELETE CASCADE,
  PRIMARY KEY (user_id, post_id)
);

CREATE TABLE IF NOT EXISTS follows_user (
  follower_id INT REFERENCES users(id) ON DELETE CASCADE,
  followee_id INT REFERENCES users(id) ON DELETE CASCADE,
  PRIMARY KEY (follower_id, followee_id)
);

CREATE TABLE IF NOT EXISTS follows_topic (
  user_id INT REFERENCES users(id) ON DELETE CASCADE,
  topic TEXT NOT NULL,
  PRIMARY KEY (user_id, topic)
);

CREATE TABLE IF NOT EXISTS events (
  id BIGSERIAL PRIMARY KEY,
  user_id INT REFERENCES users(id) ON DELETE SET NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('view','save','search','post','comment','upvote')),
  paper_id INT REFERENCES papers(id) ON DELETE SET NULL,
  query TEXT,
  ts TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS events_ts_idx ON events(ts);
CREATE INDEX IF NOT EXISTS events_user_idx ON events(user_id);

CREATE OR REPLACE VIEW library AS
SELECT p.*, COUNT(s.user_id) AS save_count
FROM papers p
JOIN saves s ON s.paper_id = p.id
GROUP BY p.id;