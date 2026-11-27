CREATE INDEX IF NOT EXISTS papers_fts_idx ON papers USING GIN (
  (setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
   setweight(to_tsvector('english', coalesce(abstract, '')), 'B'))
);