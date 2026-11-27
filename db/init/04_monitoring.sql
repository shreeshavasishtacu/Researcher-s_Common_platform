CREATE TABLE IF NOT EXISTS account_flags (
  user_id INT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  reason TEXT NOT NULL,
  score DOUBLE PRECISION,
  flagged_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS topic_alerts (
  id SERIAL PRIMARY KEY,
  topic TEXT NOT NULL,
  start_day DATE NOT NULL,
  end_day DATE NOT NULL,
  peak_count INT,
  peak_score DOUBLE PRECISION,
  detected_at TIMESTAMPTZ DEFAULT now(),
  UNIQUE (topic, start_day)
);