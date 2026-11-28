-- Downgrade only after previously issued sessions for deleted accounts have expired.
DROP TABLE IF EXISTS operator_deletions;
