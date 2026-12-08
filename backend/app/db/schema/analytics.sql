-- =====================================================================
-- FormLens AI — analytics.db schema (SYNTHETIC DATA ONLY)
--
-- Holds form-interaction analytics only. Engineer-entered values
-- (electrical readings, observations) live in a SEPARATE file,
-- responses.db, which the analytics layer never opens.
--
-- Conventions
--   * Timestamps: UTC ISO-8601 text with milliseconds, e.g. 2026-09-14T04:12:03.120Z
--   * Dates:      YYYY-MM-DD (UTC)
--   * Events are the source of truth; summary columns on form_submissions
--     are caches verified by the data-quality checks.
-- =====================================================================

CREATE TABLE dataset_metadata (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE customers (
  customer_id  TEXT PRIMARY KEY,
  name         TEXT NOT NULL,
  segment      TEXT NOT NULL CHECK (segment IN
               ('transmission_utility','distribution_utility','renewables','industrial')),
  region       TEXT NOT NULL,
  onboarded_on TEXT NOT NULL
);

-- Pseudonymous engineers. No names. Experience band is measured at coverage start.
CREATE TABLE engineers (
  engineer_id     TEXT PRIMARY KEY,
  customer_id     TEXT NOT NULL REFERENCES customers(customer_id),
  experience_band TEXT NOT NULL CHECK (experience_band IN ('lt_1y','1_3y','gt_3y')),
  active_from     TEXT NOT NULL
);

-- Asset CONFIGURATION only (drives conditional form fields). No health attributes.
CREATE TABLE transformers (
  transformer_id      TEXT PRIMARY KEY,
  customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
  site_name           TEXT NOT NULL,
  transformer_class   TEXT NOT NULL CHECK (transformer_class IN ('distribution','power')),
  phases              INTEGER NOT NULL CHECK (phases IN (1,3)),
  winding_count       INTEGER NOT NULL CHECK (winding_count IN (2,3)),
  vector_group        TEXT NOT NULL,
  tap_changer_type    TEXT NOT NULL CHECK (tap_changer_type IN ('none','off_circuit','on_load')),
  tap_positions       INTEGER,
  cooling_type        TEXT NOT NULL CHECK (cooling_type IN ('ONAN','ONAF','OFAF')),
  preservation_system TEXT NOT NULL CHECK (preservation_system IN ('conservator','sealed')),
  rated_power_mva     REAL NOT NULL CHECK (rated_power_mva > 0),
  hv_kv               REAL NOT NULL CHECK (hv_kv > 0),
  lv_kv               REAL NOT NULL CHECK (lv_kv > 0),
  manufacture_year    INTEGER NOT NULL,
  CHECK ((tap_changer_type = 'none') = (tap_positions IS NULL))
);

CREATE TABLE inspection_forms (
  form_id     TEXT PRIMARY KEY,
  form_code   TEXT NOT NULL UNIQUE,
  name        TEXT NOT NULL,
  category    TEXT NOT NULL CHECK (category IN ('electrical_test','oil_test','visual_inspection')),
  description TEXT
);

CREATE TABLE form_versions (
  form_version_id TEXT PRIMARY KEY,
  form_id         TEXT NOT NULL REFERENCES inspection_forms(form_id),
  version_number  INTEGER NOT NULL CHECK (version_number >= 1),
  effective_from  TEXT NOT NULL,          -- inclusive
  effective_to    TEXT,                   -- exclusive; NULL = current
  change_summary  TEXT,
  UNIQUE (form_id, version_number)
);

-- SurveyJS question metadata. field_key is stable across versions.
CREATE TABLE form_fields (
  field_id              TEXT PRIMARY KEY,
  form_version_id       TEXT NOT NULL REFERENCES form_versions(form_version_id),
  field_key             TEXT NOT NULL,
  label                 TEXT NOT NULL,
  page_key              TEXT NOT NULL,
  page_order            INTEGER NOT NULL,
  display_order         INTEGER NOT NULL,
  field_type            TEXT NOT NULL CHECK (field_type IN
                        ('text','number','dropdown','radiogroup','boolean','matrix','file','comment')),
  is_required           INTEGER NOT NULL CHECK (is_required IN (0,1)),
  captures_measurement  INTEGER NOT NULL CHECK (captures_measurement IN (0,1)),
  unit                  TEXT,
  validation_rule       TEXT,             -- JSON data-ENTRY rule (not an acceptance criterion)
  visibility_expression TEXT,             -- SurveyJS visibleIf
  condition_source      TEXT NOT NULL CHECK (condition_source IN ('always','asset','answer')),
  controlling_field_key TEXT,
  UNIQUE (form_version_id, field_key),
  CHECK ((condition_source = 'answer') = (controlling_field_key IS NOT NULL)),
  CHECK ((condition_source = 'always') = (visibility_expression IS NULL))
);

-- One inspection session. customer_id is derived via transformer (see v_submissions).
CREATE TABLE form_submissions (
  submission_id   TEXT PRIMARY KEY,
  form_version_id TEXT NOT NULL REFERENCES form_versions(form_version_id),
  transformer_id  TEXT NOT NULL REFERENCES transformers(transformer_id),
  engineer_id     TEXT NOT NULL REFERENCES engineers(engineer_id),
  device_type     TEXT NOT NULL CHECK (device_type IN ('mobile','tablet')),
  started_at      TEXT NOT NULL,
  ended_at        TEXT NOT NULL,
  status          TEXT NOT NULL CHECK (status IN ('submitted','abandoned')),
  CHECK (ended_at >= started_at)
);

-- Applicability snapshot: one row for EVERY field of the submission's form version.
CREATE TABLE submission_fields (
  submission_id        TEXT NOT NULL REFERENCES form_submissions(submission_id),
  field_id             TEXT NOT NULL REFERENCES form_fields(field_id),
  applicability        TEXT NOT NULL CHECK (applicability IN ('applicable','hidden','undetermined')),
  applicability_reason TEXT NOT NULL,
  PRIMARY KEY (submission_id, field_id)
);

CREATE TABLE analytics_events (
  event_id       INTEGER PRIMARY KEY,
  submission_id  TEXT    NOT NULL REFERENCES form_submissions(submission_id),
  sequence_no    INTEGER NOT NULL CHECK (sequence_no >= 1),
  event_type     TEXT    NOT NULL CHECK (event_type IN (
                   'form_started','field_viewed','field_started','validation_error',
                   'field_completed','field_corrected','field_skipped',
                   'form_submitted','form_abandoned')),
  field_id       TEXT REFERENCES form_fields(field_id),
  occurred_at    TEXT    NOT NULL,
  duration_ms    INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
  error_code     TEXT CHECK (error_code IN
                   ('required_missing','out_of_range','invalid_format','unit_mismatch')),
  abandon_reason TEXT CHECK (abandon_reason IN ('closed_without_submit','inactivity_timeout')),
  UNIQUE (submission_id, sequence_no),
  CHECK ((event_type IN ('form_started','form_submitted','form_abandoned')) = (field_id IS NULL)),
  CHECK ((event_type = 'validation_error') = (error_code IS NOT NULL)),
  CHECK ((event_type = 'form_abandoned')   = (abandon_reason IS NOT NULL)),
  CHECK ((event_type IN ('field_completed','field_corrected')) = (duration_ms IS NOT NULL))
);

CREATE INDEX ix_events_field_type   ON analytics_events(field_id, event_type);
CREATE INDEX ix_events_type_time    ON analytics_events(event_type, occurred_at);
CREATE INDEX ix_sub_started         ON form_submissions(started_at);
CREATE INDEX ix_sub_transformer     ON form_submissions(transformer_id);
CREATE INDEX ix_sub_version         ON form_submissions(form_version_id);
CREATE INDEX ix_subfields_field     ON submission_fields(field_id, applicability);
CREATE INDEX ix_fields_version      ON form_fields(form_version_id);

-- ---------------------------------------------------------------------
-- Analysis views. engineer_id is deliberately NOT exposed (privacy).
-- ---------------------------------------------------------------------

CREATE VIEW v_submissions AS
SELECT
  s.submission_id,
  s.form_version_id,
  fv.version_number,
  f.form_id,
  f.form_code,
  f.name                    AS form_name,
  s.transformer_id,
  t.customer_id,
  e.experience_band,
  s.device_type,
  s.started_at,
  s.ended_at,
  s.status,
  substr(s.started_at, 1, 7) AS started_month,
  substr(s.started_at, 1, 10) AS started_date,
  t.transformer_class,
  t.phases,
  t.winding_count,
  t.vector_group,
  t.tap_changer_type,
  t.tap_positions,
  t.cooling_type,
  t.preservation_system
FROM form_submissions s
JOIN form_versions    fv ON fv.form_version_id = s.form_version_id
JOIN inspection_forms f  ON f.form_id          = fv.form_id
JOIN transformers     t  ON t.transformer_id   = s.transformer_id
JOIN engineers        e  ON e.engineer_id      = s.engineer_id;

-- One row per APPLICABLE field instance (submission x field). Hidden and
-- undetermined instances are excluded here by design; every field-level
-- metric is an aggregate over this view.
CREATE VIEW v_field_instances AS
WITH agg AS (
  SELECT
    submission_id,
    field_id,
    SUM(event_type = 'field_viewed')     AS n_viewed,
    SUM(event_type = 'field_started')    AS n_started,
    SUM(event_type = 'field_completed')  AS n_completed,
    SUM(event_type = 'validation_error') AS n_validation_errors,
    SUM(event_type = 'field_corrected')  AS n_corrections,
    SUM(event_type = 'field_skipped')    AS n_skipped,
    MAX(CASE WHEN event_type = 'field_completed' THEN duration_ms END) AS completion_ms
  FROM analytics_events
  WHERE field_id IS NOT NULL
  GROUP BY submission_id, field_id
),
last_interaction AS (
  -- Abandonment point: field of the last field-INTERACTION event
  -- (field_viewed excluded: a page render is not an interaction).
  SELECT e.submission_id, e.field_id
  FROM analytics_events e
  JOIN (
    SELECT submission_id, MAX(sequence_no) AS seq
    FROM analytics_events
    WHERE event_type IN ('field_started','validation_error','field_completed',
                         'field_corrected','field_skipped')
    GROUP BY submission_id
  ) m ON m.submission_id = e.submission_id AND m.seq = e.sequence_no
)
SELECT
  sf.submission_id,
  sf.field_id,
  ff.field_key,
  ff.label          AS field_label,
  ff.field_type,
  ff.page_key,
  ff.display_order,
  ff.is_required,
  ff.captures_measurement,
  vs.form_code,
  vs.form_version_id,
  vs.version_number,
  vs.customer_id,
  vs.transformer_id,
  vs.experience_band,
  vs.device_type,
  vs.status         AS submission_status,
  vs.started_at,
  vs.started_month,
  vs.transformer_class,
  vs.phases,
  vs.winding_count,
  vs.tap_changer_type,
  vs.tap_positions,
  vs.preservation_system,
  vs.cooling_type,
  CASE WHEN COALESCE(a.n_viewed, 0)    > 0 THEN 1 ELSE 0 END AS viewed,
  CASE WHEN COALESCE(a.n_started, 0)   > 0 THEN 1 ELSE 0 END AS started,
  CASE WHEN COALESCE(a.n_completed, 0) > 0 THEN 1 ELSE 0 END AS completed,
  a.completion_ms,
  COALESCE(a.n_validation_errors, 0) AS n_validation_errors,
  COALESCE(a.n_corrections, 0)       AS n_corrections,
  CASE WHEN COALESCE(a.n_skipped, 0) > 0 AND COALESCE(a.n_completed, 0) = 0 THEN 1 ELSE 0 END AS final_skipped,
  CASE WHEN COALESCE(a.n_skipped, 0) > 0 AND COALESCE(a.n_completed, 0) > 0 THEN 1 ELSE 0 END AS deferred,
  CASE WHEN vs.status = 'abandoned' AND li.field_id IS NOT NULL THEN 1 ELSE 0 END AS is_exit_point
FROM submission_fields sf
JOIN form_fields   ff ON ff.field_id      = sf.field_id
JOIN v_submissions vs ON vs.submission_id = sf.submission_id
LEFT JOIN agg a
       ON a.submission_id = sf.submission_id AND a.field_id = sf.field_id
LEFT JOIN last_interaction li
       ON li.submission_id = sf.submission_id AND li.field_id = sf.field_id
WHERE sf.applicability = 'applicable';
