const { randomInt } = require("node:crypto");
const { eligible, BankError, fingerprint } = require("./questionBank");
const { selectGroups } = require("./customPractice");
const { listAttempts, readAttemptFromFolder, readLegacyAttempt } = require("../utils/fileStore");
const { calculateResult } = require("../../shared/scoring.mjs");

const day = 86400000;
const intervals = [1, 3, 7, 14, 30];
const strategies = ["due", "wrong", "repeat", "skipped", "slow", "weak", "fresh"];
const pct = (num, den) => den ? Math.round(1000 * num / den) / 10 : null;

function empty() {
  return { correct: 0, wrong: 0, skipped: 0, seconds: 0, timed: 0, slow: 0,
    weighted: 0, weight: 0, distinct: 0, latestCorrect: 0 };
}

function summary(stats) {
  const { correct, wrong, skipped, slow, distinct, latestCorrect } = stats;
  const answered = correct + wrong;
  return { correct, wrong, skipped, slow, answered, distinct,
    accuracy: pct(correct, answered), adjusted: pct(stats.weighted, stats.weight),
    latestAccuracy: pct(latestCorrect, distinct),
    weak: distinct >= 3 && latestCorrect / distinct < 0.7,
    average: stats.timed ? Math.round(10 * stats.seconds / stats.timed) / 10 : null };
}

function accumulate(stats, q) {
  const weight = q.difficulty === "hard" ? 2 : q.difficulty === "moderate" ? 1.5 : 1;
  let latest;
  for (const e of q.events) {
    stats[e.result]++;
    if (e.result === "skipped") continue;
    latest = e;
    stats.weight += weight;
    if (e.result === "correct") stats.weighted += weight;
    if (e.slow) stats.slow++;
    if (e.seconds != null) {
      stats.seconds += e.seconds;
      stats.timed++;
    }
  }
  if (latest) {
    stats.distinct++;
    if (latest.result === "correct") stats.latestCorrect++;
  }
}

// A retry on the same day can fix a miss, but cannot earn extra spaced intervals.
function schedule(events) {
  let due = null, step = 0, misses = 0;
  for (const e of events) {
    if (e.result === "wrong") misses++;
    if (e.result !== "correct" || e.slow) {
      step = 0;
      due = e.at + (e.slow ? day : 0);
    } else if (due != null && e.at >= due) {
      due = e.at + intervals[step] * day;
      step = Math.min(step + 1, intervals.length - 1);
    }
  }
  return { due, misses };
}

function mockRow(saved, source, at) {
  const { score, maxScore, correct, wrong, unattempted } = saved.summary;
  return { at, source, name: saved.questions.testName, correct, wrong, skipped: unattempted,
    score, maxScore, percent: pct(score, maxScore), accuracy: pct(correct, correct + wrong),
    seconds: saved.submission.totalTimeSeconds };
}

// Rebuild from stored snapshots so deletion and allocation changes take effect on the next read.
// Never join an imported JSON question to a bank question by its local ID.
function history(db, byId, compare) {
  const submitted = new Map(db.prepare("SELECT * FROM bank_attempts WHERE status='submitted'")
    .all().map(row => [row.attempt_id, row]));
  const mocks = [];
  const folders = new Set([...submitted.values()].map(r => r.attempt_folder));
  let loaded = 0, damaged = 0;
  for (const mode of ["quiz", "mock"]) {
    for (const entry of listAttempts(mode)) {
      if (!folders.has(entry.folderName) && !(compare && mode === "mock")) continue;
      let saved;
      try {
        saved = entry.subject === "legacy" ? readLegacyAttempt(mode, entry.folderName)
          : readAttemptFromFolder(mode, entry.subject, entry.folderName);
      } catch {
        if (!folders.has(entry.folderName)) damaged++;
        continue;
      }
      const test = saved?.questions;
      const responses = saved?.submission?.responses;
      const at = Date.parse(saved?.submission?.submittedAt);
      if (!test || !responses || !saved.summary || !Number.isFinite(at)) continue;
      if (!test.bankAttemptId) {
        if (compare && mode === "mock") {
          // Older summaries omit maxScore. Use their own snapshot and marking scheme.
          try {
            const summary = calculateResult(test, responses);
            if (!Number.isFinite(summary.score) || !(summary.maxScore > 0)) damaged++;
            else mocks.push(mockRow({ ...saved, summary }, "JSON", at));
          } catch {
            damaged++;
          }
        }
        continue;
      }
      const row = submitted.get(test.bankAttemptId);
      if (!row || row.attempt_folder !== entry.folderName || row.id !== fingerprint(test)) continue;
      const items = test.sections.flatMap(s => s.questions);
      if (items.some(q => !responses[q.questionId] || !Object.hasOwn(responses[q.questionId], "selectedOptionId") ||
          (responses[q.questionId].selectedOptionId != null &&
           !q.options.some(o => o.id === responses[q.questionId].selectedOptionId)))) continue;
      submitted.delete(test.bankAttemptId);
      if (compare && mode === "mock") mocks.push(mockRow(saved, row.kind, at));
      let included = false;
      for (const item of items) {
        const q = byId.get(item.questionId);
        if (!q) continue;
        included = true;
        const { selectedOptionId, timeSpentSeconds } = responses[item.questionId];
        const result = selectedOptionId == null ? "skipped" :
          selectedOptionId === item.correctOptionId ? "correct" : "wrong";
        const seconds = Number.isFinite(timeSpentSeconds) && timeSpentSeconds >= 0 ? timeSpentSeconds : null;
        const slow = result === "correct" && q.target > 0 && seconds > 1.5 * q.target;
        q.events.push({ result, slow, seconds, at });
      }
      if (included) loaded++;
    }
  }
  return { mocks: mocks.sort((a, b) => b.at - a.at), loaded, missing: submitted.size + damaged };
}

function bucket(map, key) {
  if (!map.has(key)) map.set(key, empty());
  return map.get(key);
}

function analyze(db, subject, now, compare) {
  const pool = db.prepare(eligible + `
    SELECT q.id, q.subject, q.topic_id, q.passage_id, q.difficulty,
      q.estimated_time_seconds AS target, q.question_number AS number,
      p.exam_date AS date, p.shift_label AS shift, p.id AS paper,
      EXISTS(SELECT 1 FROM question_starts s WHERE s.question_id=q.id) AS seen
    FROM eligible q JOIN papers p ON p.id=q.paper_id
    WHERE q.subject IS NOT NULL AND (q.passage_id IS NULL OR NOT EXISTS (
      SELECT 1 FROM questions member WHERE member.passage_id=q.passage_id
        AND member.subject IS NOT q.subject
    ))
    ORDER BY q.paper_id,q.question_number`).all();
  const subjects = [...new Set(pool.map(q => q.subject))].sort();
  if (typeof subject !== "string" || (subject && !subjects.includes(subject)))
    throw new BankError(400, "Select an available subject.");
  const selected = pool.filter(q => !subject || q.subject === subject);
  const catalog = new Map(db.prepare("SELECT id,name,parent_id FROM topics").all().map(t => [t.id, t]));
  const byId = new Map(selected.map(q => [q.id, { ...q, events: [] }]));
  const saved = history(db, byId, compare);
  const total = empty(), topics = new Map(), levels = new Map(), sections = new Map();
  const log = [], groups = new Map();
  let exposed = 0;
  for (const q of byId.values()) {
    const key = q.passage_id ? "passage:" + q.passage_id : "question:" + q.id;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(q);
    if (q.seen) exposed++;
    q.lineage = [];
    let node = catalog.get(q.topic_id);
    while (node && !q.lineage.includes(node.id)) {
      q.lineage.unshift(node.id);
      node = catalog.get(node.parent_id);
    }
    if (!q.events.length) continue;
    q.events.sort((a,b) => a.at - b.at);
    for (const stats of [total, bucket(sections, q.subject), bucket(levels, q.difficulty || "unrated")])
      accumulate(stats, q);
    for (const id of q.lineage) {
      const stats = bucket(topics, id);
      stats.subject = q.subject;
      accumulate(stats, q);
    }
    const { due, misses } = schedule(q.events);
    const last = q.events.at(-1);
    q.priority = [];
    if (due != null && due <= now) q.priority.push("due");
    if (last.result === "wrong" && misses >= 2) q.priority.push("repeat");
    if (last.result !== "correct") q.priority.push(last.result);
    if (last.slow) q.priority.push("slow");
    if (due != null) {
      log.push({ subject: q.subject, label: catalog.get(q.topic_id)?.name || "Unclassified",
        paper: q.paper, date: q.date, shift: q.shift, number: q.number, target: q.target,
        due, misses, events: q.events, flags: q.priority });
    }
  }
  const topicRows = [...topics].map(([id,stats]) => ({
    ...catalog.get(id), subject: stats.subject, ...summary(stats),
  }));
  const weak = new Set(topicRows.filter(r => r.weak).map(r => r.id));
  const queues = Object.fromEntries(strategies.map(k => [k, []]));
  for (const group of groups.values()) {
    // Preserve the complete passage even when only one member needs revision.
    if (group.every(q => !q.seen)) {
      queues.fresh.push(group);
      if (group.some(q => q.lineage.some(id => weak.has(id)))) queues.weak.push(group);
    }
    for (const k of ["due","wrong","repeat","skipped","slow"])
      if (group.some(q => q.priority?.includes(k))) queues[k].push(group);
  }
  log.sort((a,b) => a.due - b.due || b.misses - a.misses);
  const statsRows = map => [...map].map(([name,stats]) => ({ name, ...summary(stats) }));
  const sizes = {}, counts = {};
  for (const k of strategies) {
    counts[k] = 0;
    let bits = 1n;
    for (const group of queues[k]) {
      counts[k] += group.length;
      bits = (bits | bits << BigInt(group.length)) & ((1n << 101n) - 1n);
    }
    sizes[k] = Array.from({ length: 100 }, (_,i) => i+1).filter(n => (bits >> BigInt(n)) & 1n);
  }
  return { queues, report: { ...saved, subjects, subject, total: summary(total), exposed,
    available: selected.length, topics: topicRows, sections: statsRows(sections), levels: statsRows(levels),
    log, counts, sizes, now } };
}

function analytics(db, subject = "") {
  return analyze(db, subject, Date.now(), true).report;
}

function revision(db, input, count) {
  if (!input || !strategies.includes(input.strategy) || !Number.isSafeInteger(count) ||
      count < 1 || count > 100 || Object.keys(input).some(k => !["strategy","subject"].includes(k)))
    throw new BankError(400, "Choose a revision set and a size from 1 to 100.");
  const { queues } = analyze(db, input.subject, Date.now(), false);
  const groups = queues[input.strategy];
  if (!groups.length) throw new BankError(409, "No matches remain. Refresh Analytics.");
  for (let i = groups.length - 1; i > 0; i--) {
    const j = randomInt(i + 1);
    [groups[i],groups[j]] = [groups[j],groups[i]];
  }
  if (input.strategy === "due") {
    const priority = group => group.reduce((n,q) => {
      if (!q.priority?.includes("due")) return n;
      return Math.max(n, q.priority.includes("repeat") ? 4 : q.priority.includes("wrong") ? 3 :
        q.priority.includes("skipped") ? 1 : 2);
    }, 0);
    groups.sort((a,b) => priority(b) - priority(a));
  }
  return selectGroups(groups.map(group => group.map(q => q.id)), count);
}

module.exports = { analytics, revision, schedule };
