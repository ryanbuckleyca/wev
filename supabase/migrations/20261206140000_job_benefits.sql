-- Benefits the posting itself names. Each item is {label, quote}, and the
-- quote has to be a span of the posting or the processor drops the item.
-- qualifications already exists; it now holds {kind, label, quote} for
-- education and experience requirements, under the same quote rule.

ALTER TABLE jobs ADD COLUMN IF NOT EXISTS benefits jsonb;

COMMENT ON COLUMN jobs.benefits IS
  'Benefits the posting explicitly offers. Each item is {label, quote}; the quote is verbatim from the posting. Empty array when none are stated.';

COMMENT ON COLUMN jobs.qualifications IS
  'Education and experience requirements the posting explicitly states. Each item is {kind, label, quote}. Empty array when none are stated.';
