ALTER TABLE namespace ADD COLUMN personal BOOLEAN NOT NULL DEFAULT FALSE;

-- The default provisioner generates personal-<8 lowercase hex digits>, with
-- optional collision suffixes from 2 through 64. Backfill that format only.
UPDATE namespace
SET personal = TRUE
WHERE type = 'TEAM'
  AND slug ~ '^personal-[0-9a-f]{8}(-([2-9]|[1-5][0-9]|6[0-4]))?$';

-- If a prior deployment used custom templates, review its provisioning
-- records and mark only confirmed personal namespaces by their stable IDs.
-- UPDATE namespace SET personal = TRUE WHERE type = 'TEAM' AND id IN (123, 456);
