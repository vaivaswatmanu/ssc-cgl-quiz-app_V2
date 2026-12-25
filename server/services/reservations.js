const { BankError, eligible, listPapers } = require("./questionBank");

function overview(db) {
  const totals = db.prepare(`${eligible}
    SELECT (SELECT count(*) FROM questions) AS questions,
      (SELECT count(*) FROM eligible) AS available,
      (SELECT count(*) FROM questions WHERE validation_status='needs_review') AS review,
      (SELECT count(*) FROM eligible WHERE topic_id IS NOT NULL) AS tagged,
      (SELECT count(*) FROM eligible WHERE difficulty IS NOT NULL) AS rated,
      (SELECT count(*) FROM eligible WHERE difficulty IS NOT NULL AND difficulty_source='ai_estimate') AS aiRated,
      (SELECT count(*) FROM eligible WHERE difficulty IS NOT NULL AND difficulty_source='rule_estimate') AS ruleRated,
      (SELECT count(*) FROM bank_attempts WHERE status='submitted') AS submissions,
      (SELECT count(*) FROM bank_attempts WHERE status='started') AS open,
      (SELECT count(*) FROM custom_attempts) AS custom`).get();
  const targets = db.prepare("SELECT cycle, practice_percent FROM allocation_targets ORDER BY cycle DESC").all();
  return { totals, targets, papers: listPapers(db) };
}

function allocate(db, body) {
  const { confirmed, changes, targets } = body || {};
  if (confirmed !== true || !Array.isArray(changes) || !Array.isArray(targets) ||
      !(changes.length || targets.length))
    throw new BankError(400, "Review and confirm your changes first.");
  const update = db.prepare(`UPDATE papers SET usage_type=?, updated_at=CURRENT_TIMESTAMP
    WHERE id=? AND usage_type=?`);
  const assigned = new Set();
  const valid = ["practice", "reserved", "unassigned"];
  for (const row of changes) {
    if (!row || typeof row.id !== "string" || assigned.has(row.id) || row.from === row.to ||
        !valid.includes(row.from) || !valid.includes(row.to))
      throw new BankError(400, "Invalid shift assignment.");
    assigned.add(row.id);
    if (update.run(row.to, row.id, row.from).changes !== 1)
      throw new BankError(409, "Shift status changed. Reload before assigning papers.");
  }
  const changeTarget = db.prepare(`UPDATE allocation_targets SET practice_percent=?
    WHERE cycle=? AND practice_percent=?`);
  const cycles = new Set();
  for (const row of targets) {
    if (!row || typeof row.cycle !== "string" || cycles.has(row.cycle) ||
        ![row.from, row.to].every((n) => Number.isInteger(n) && n >= 0 && n <= 100))
      throw new BankError(400, "Use whole percentages from 0 to 100.");
    cycles.add(row.cycle);
    if (changeTarget.run(row.to, row.cycle, row.from).changes !== 1)
      throw new BankError(409, "Targets changed. Reload before saving.");
  }
  return overview(db);
}

module.exports = { overview, allocate };
