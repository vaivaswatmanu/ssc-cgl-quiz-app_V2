const { randomInt } = require("node:crypto");
const { BankError, eligible } = require("./questionBank");

function filters(input) {
  const values = ["exam", "subject", "topic", "difficulty", "exposure", "yearField", "from", "to"];
  if (!input || Array.isArray(input) || typeof input !== "object" ||
      Object.keys(input).some((key) => !values.includes(key)) ||
      Object.values(input).some((v) => typeof v !== "string" || v.length > 200) ||
      !["", "easy", "moderate", "hard", "unrated"].includes(input.difficulty ?? "") ||
      !["", "seen", "unseen"].includes(input.exposure ?? "") ||
      !["cycle", "date"].includes(input.yearField ?? "cycle") ||
      [input.from, input.to].some((year) => year && !/^\d{4}$/.test(year)) ||
      (input.from && input.to && input.from > input.to))
    throw new BankError(400, "Check the practice filters and year range.");
  return input;
}

function pool(db, input) {
  const f = filters(input);
  const questions = db.prepare(`${eligible}
    SELECT q.id, q.passage_id, q.subject, q.topic_id, q.difficulty,
           p.exam, p.exam_year, substr(p.exam_date, 1, 4) AS date_year,
           EXISTS(SELECT 1 FROM question_starts s WHERE s.question_id=q.id) AS seen
    FROM eligible q JOIN papers p ON p.id=q.paper_id
    ORDER BY p.id, q.question_number, q.id`).all();
  const taxonomy = new Map(db.prepare("SELECT id, parent_id, subject, name FROM topics")
    .all().map((t) => [t.id, t]));
  const topics = new Map();
  const groups = new Map();
  const exams = new Set(), subjects = new Set(), years = new Set();
  for (const q of questions) {
    if (q.exam) exams.add(q.exam);
    const year = f.yearField === "date" ? q.date_year : q.exam_year;
    if (year) years.add(String(year));
    if (q.subject) subjects.add(q.subject);
    const ancestors = new Set();
    let node = taxonomy.get(q.topic_id);
    while (node && !ancestors.has(node.id)) {
      ancestors.add(node.id);
      topics.set(node.id, node);
      node = taxonomy.get(node.parent_id);
    }
    const key = q.passage_id ? "p:" + q.passage_id : "q:" + q.id;
    const group = groups.get(key) || { ids: [], valid: true, subject: q.subject };
    group.ids.push(q.id);
    // Every member must match. Never split a shared passage to meet the count.
    if (!q.subject || q.subject !== group.subject || (f.exam && q.exam !== f.exam) ||
        (f.from && (!year || Number(year) < Number(f.from))) ||
        (f.to && (!year || Number(year) > Number(f.to))) ||
        (f.subject && q.subject !== f.subject) ||
        (f.topic && !ancestors.has(f.topic)) ||
        (f.difficulty && (q.difficulty ?? "unrated") !== f.difficulty) ||
        (f.exposure && Boolean(q.seen) !== (f.exposure === "seen"))) group.valid = false;
    groups.set(key, group);
  }
  return {
    groups: [...groups.values()].filter((g) => g.valid).map((g) => g.ids),
    exams: [...exams].sort(), subjects: [...subjects].sort(), years: [...years].sort(),
    topics: [...topics.values()].sort((a, b) => a.name.localeCompare(b.name)),
  };
}

// The bit at index n indicates whether intact groups can make exactly n questions.
function reachable(groups) {
  let sizes = 1n;
  for (const group of groups) sizes |= sizes << BigInt(group.length);
  return sizes;
}

function preview(db, input) {
  const { groups, ...choices } = pool(db, input);
  const sizes = reachable(groups).toString(2);
  const counts = [];
  for (let n = 1; n < sizes.length; n++) if (sizes.at(-1-n) === "1") counts.push(n);
  return { ...choices, counts, available: sizes.length-1 };
}

function draw(db, input, count) {
  if (!Number.isSafeInteger(count) || count < 1)
    throw new BankError(400, "Enter a positive whole question count.");
  const { groups } = pool(db, input);
  for (let i = groups.length-1; i > 0; i--) {
    const j = randomInt(i+1);
    [groups[i], groups[j]] = [groups[j], groups[i]];
  }
  return selectGroups(groups, count);
}

function selectGroups(groups, count) {
  const total = groups.reduce((n, group) => n + group.length, 0);
  if (count > total) throw new BankError(409, "Not enough eligible questions. Refresh your filters.");
  if (count === total) return groups.flat();
  if (groups.length === total) return groups.slice(0, count).flat();
  // Remember one path to each sum, using each shuffled group at most once.
  const path = new Map([[0, null]]);
  for (const group of groups) {
    for (const size of [...path.keys()]) {
      const next = size + group.length;
      if (next <= count && !path.has(next)) path.set(next, group);
    }
    if (path.has(count)) break;
  }
  if (!path.has(count))
    throw new BankError(409, "Choose a count that keeps the shared passages together.");
  const selected = [];
  while (count) {
    const group = path.get(count);
    selected.push(...group);
    count -= group.length;
  }
  return selected;
}

module.exports = { preview, draw, selectGroups };
