-- =====================================================================
-- FormLens AI — responses.db schema (SYNTHETIC DATA ONLY)
--
-- Final committed field values, including synthetic electrical test
-- readings and observations. Kept in a SEPARATE database file so that the
-- usability-analytics layer and the AI agent cannot read them.
--
-- These values are random synthetic numbers within plausible entry ranges.
-- They carry NO information about transformer condition and must never be
-- interpreted as a health diagnosis.
-- =====================================================================

CREATE TABLE responses_metadata (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE field_responses (
  submission_id TEXT NOT NULL,   -- logical FK to analytics.db form_submissions
  field_id      TEXT NOT NULL,   -- logical FK to analytics.db form_fields
  value_text    TEXT,            -- text / choice / JSON (matrix) / file reference
  value_numeric REAL,
  unit          TEXT,
  PRIMARY KEY (submission_id, field_id)
);
