const { test } = require("node:test");
const assert = require("node:assert/strict");
const { setup } = require("./phase5-fixture.cjs");
const { schedule } = require("../server/services/analytics");
const { saveAttempt, readAttempt } = require("../server/utils/fileStore");
const { initialSession, sessionReducer } = require("../client/src/utils/testSession.js");

const settings = { positive: 2, penalty: 0.5, timer: { type: "practice", durationMinutes: 10 } };

async function bank(t) {
  const { api, db, close } = await setup();
  t.after(close);
  db.exec(`
    INSERT INTO topics VALUES ('language','English','Language',NULL),
      ('grammar','English','Grammar','language'),('verbs','English','Verbs','grammar'),
      ('secret','Math','Private topic',NULL);
    UPDATE questions SET topic_id='verbs',difficulty='moderate' WHERE id IN ('q1','q2');
    UPDATE questions SET topic_id='secret' WHERE id='q6';
    UPDATE papers SET exam_year=2023 WHERE id='demo';
  `);
  async function request(url, body, expected = 200) {
    const result = await fetch(api + "/papers" + url, body ? {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    } : {});
    const value = result.status === 204 ? null : await result.json();
    assert.equal(result.status, expected, value?.message);
    return value;
  }
  const options = (filters = {}, status) => request("/custom/options", { filters }, status);
  const generate = (count, filters = {}, status = 201) =>
    request("/custom/generate", { ...settings, count, filters }, status);
  return { db, request, options, generate, api };
}

function submission(test) {
  const state = sessionReducer(initialSession(test, 0), { type: "finish", now: 3000 });
  return { positive: test.marking.correct, penalty: -test.marking.wrong,
    timer: test.timer, submission: state.submission };
}

test("revision spacing advances only after due reviews and resets after a miss", () => {
  const day = 86400000;
  const events = [];
  const add = (at, result = "correct", slow = false) => {
    events.push({ at: at * day, result, slow });
    return schedule(events).due;
  };
  assert.equal(add(0), null);
  assert.equal(add(1, "wrong"), day);
  assert.equal(add(1), 2 * day);
  assert.equal(add(1.5), 2 * day);
  assert.equal(add(2), 5 * day);
  assert.equal(add(5), 12 * day);
  assert.equal(add(12), 26 * day);
  assert.equal(add(26), 56 * day);
  assert.equal(add(56, "correct", true), 57 * day);
  assert.equal(add(58, "skipped"), 58 * day);
  assert.equal(add(59), 60 * day);
});

test("legacy mocks with reused IDs compare without changing bank stats or saved scores", async (t) => {
  const { request } = await bank(t);
  const questions = structuredClone(require("../client/src/sample-data/sample-mock.json"));
  const items = questions.sections.flatMap(section => section.questions);
  items[0].questionId = "q1";
  const submission = { submittedAt: new Date().toISOString(), totalTimeSeconds: 20,
    responses: { q1: { selectedOptionId: items[0].correctOptionId } } };
  const summary = { score: 2 };
  const saved = saveAttempt({ questions, submission, summary });
  const data = await request("/analytics");
  assert.equal(data.mocks.length, 1);
  assert.equal(data.mocks[0].maxScore, items.length * 2);
  assert.equal(data.mocks[0].correct, 1);
  assert.equal(data.total.answered, 0);
  assert.equal(data.exposed, 0);
  assert.deepEqual(readAttempt("mock", saved.folderName).summary, summary);
});

test("analytics uses submitted snapshots, not starts, and revision keeps complete passages", async (t) => {
  const { db, request } = await bank(t);
  db.exec("UPDATE questions SET estimated_time_seconds=10, difficulty=CASE WHEN id='q1' THEN 'hard' ELSE 'easy' END");
  const report = () => request("/analytics");
  const revise = (strategy, count, status = 201, extra = {}) => request("/custom/generate",
    { ...settings, revision: { subject: "", strategy, ...extra }, count }, status);
  const initial = await report();
  assert.equal(initial.total.accuracy, null);
  assert.equal(initial.counts.fresh, 3);
  assert.equal(initial.counts.due, 0);
  const test = await request("/demo/start", settings, 201);
  const started = await report();
  assert.equal(started.exposed, 3);
  assert.equal(started.total.skipped, 0);
  const body = submission(test);
  Object.assign(body.submission.responses.q1, { selectedOptionId: "B", timeSpentSeconds: 16 });
  Object.assign(body.submission.responses.q2, { selectedOptionId: "A", timeSpentSeconds: 4 });
  const url = "/attempts/" + test.bankAttemptId + "/submit";
  await request(url, body);
  await request(url, body);
  const data = await report();
  assert.equal(data.total.accuracy, 50);
  assert.equal(data.total.adjusted, 66.7);
  assert.equal(data.total.average, 10);
  assert.equal(data.total.skipped, 1);
  assert.equal(data.total.slow, 1);
  assert.equal(data.topics.find(row => row.name === "Verbs").answered, 2);
  assert.equal(data.mocks.length, 1);
  assert.equal(data.counts.slow, 2);
  assert.deepEqual(data.sizes.wrong, [2]);
  assert.doesNotMatch(JSON.stringify(data), /q6|Private topic|Prompt|solution|correctOptionId|selectedOptionId/);
  assert.equal((await request("/analytics?subject=Math")).total.answered, 0);
  await request("/analytics?subject=missing", null, 400);
  await revise("wrong", 1, 409);
  await revise("bad", 2, 400);
  await revise("wrong", 2, 400, { ids: ["q6"] });
  const second = await revise("wrong", 2);
  assert.deepEqual(second.sections[0].questions.map(q => q.questionId), ["q1", "q2"]);
  assert.doesNotMatch(JSON.stringify(second), /correctOptionId|solution/);
  const retry = submission(second);
  retry.submission.responses.q1.selectedOptionId = "B";
  retry.submission.responses.q2.selectedOptionId = "A";
  await request("/attempts/" + second.bankAttemptId + "/submit", retry);
  const repeated = await report();
  assert.equal(repeated.log.find(q => q.misses === 2).events.length, 2);
  assert.equal(repeated.counts.repeat, 2);
  assert.equal(repeated.total.weak, false);
  db.exec("UPDATE papers SET usage_type='reserved' WHERE id='demo'");
  assert.equal((await report()).log.length, 0);
  await revise("repeat", 2, 409);
  assert.equal(db.prepare("SELECT count(*) AS n FROM custom_attempts").get().n, 1);
});

test("weak area draw uses distinct latest answers, respects eligibility and omits seen IDs", async (t) => {
  const { db, request } = await bank(t);
  db.exec(`
    UPDATE questions SET subject='English', section_id='first', section_question_number=3,topic_id='verbs' WHERE id='q3';
    UPDATE questions SET subject='English',topic_id='verbs' WHERE id='q7';
    UPDATE papers SET usage_type='practice' WHERE id='hold';
  `);
  const test = await request("/demo/start", settings, 201);
  const body = submission(test);
  for (const r of Object.values(body.submission.responses)) r.selectedOptionId = "A";
  await request("/attempts/" + test.bankAttemptId + "/submit", body);
  const data = await request("/analytics");
  assert.equal(data.topics.find(r => r.name === "Verbs").weak, true);
  assert.equal(data.counts.weak, 1);
  await request("/custom/generate", { ...settings,
    revision: { strategy: "weak", subject: "English" }, count: 2 }, 409);
  const fresh = await request("/custom/generate", { ...settings,
    revision: { strategy: "weak", subject: "English" }, count: 1 }, 201);
  assert.equal(fresh.sections[0].questions[0].questionId, "q7");
  assert.equal((await request("/analytics")).counts.weak, 0);
});

test("custom filters, topic ancestry, cycle vs sitting, exact count and atomic passages", async (t) => {
  const { db, generate, options, request } = await bank(t);
  const all = await options();
  assert.equal((await request("/overview")).totals.aiRated, 0);
  db.exec("UPDATE questions SET difficulty='moderate',difficulty_source='ai_estimate' WHERE id IN ('q1','q6')");
  assert.equal((await request("/overview")).totals.aiRated, 1);
  db.exec("UPDATE questions SET difficulty_source='rule_estimate' WHERE id IN ('q2','q6')");
  assert.equal((await request("/overview")).totals.ruleRated, 1);
  assert.deepEqual(all.counts, [1, 2, 3]);
  assert.doesNotMatch(JSON.stringify(all), /Private|Prompt|solution|q6|correct_option/);
  assert.equal((await options({ from: "2024" })).available, 0);
  assert.equal((await options({ yearField: "date", from: "2024" })).available, 3);
  assert.equal((await options({ difficulty: "unrated" })).available, 1);
  const filters = { topic: "language", exam: "CGL", difficulty: "moderate", subject: "English" };
  assert.deepEqual((await options(filters)).counts, [2]);
  await generate(1, filters, 409);
  await generate(7, {}, 409);
  await generate(0, {}, 400);
  await options({ from: "2026", to: "2025" }, 400);
  await options({ questionIds: ["q6"] }, 400);
  assert.equal(db.prepare("SELECT count(*) n FROM custom_attempts").get().n, 0);
  const set = await generate(2, filters);
  assert.deepEqual(set.sections[0].questions.map(q => q.questionId), ["q1", "q2"]);
  assert.doesNotMatch(JSON.stringify(set), /correctOption|solution|answerKey|Prompt [4567]/);
  assert.equal((await options({ exposure: "unseen" })).available, 1);
  const path = "/attempts/" + set.bankAttemptId;
  await request(path + "/assets/diagram", null, 404);
  await request(path + "/abandon", {}, 204);
  await request(path + "/submit", submission(set), 404);
  assert.equal((await options({ exposure: "seen" })).available, 2);
  db.exec("UPDATE questions SET difficulty='hard' WHERE id='q1'");
  assert.equal((await options(filters)).available, 0);
});

test("mixed-paper draw keeps IDs, selected images and order for scoring and retry", async (t) => {
  const { db, request, generate, api } = await bank(t);
  db.exec("UPDATE papers SET usage_type='practice' WHERE id='hold'");
  const set = await generate(4);
  const path = "/attempts/" + set.bankAttemptId;
  const qs = set.sections.flatMap(s => s.questions);
  assert.equal(set.mode, "mock");
  assert.deepEqual(qs.map(q => q.questionId).sort(), ["q1","q2","q3","q7"]);
  assert.equal((await fetch(api + qs.find(q => q.images.length).images[0])).status, 200);
  await request(path + "/assets/hidden", null, 404);
  const response = submission(set);
  await request(path + "/submit", { ...response, positive: 10 }, 409);
  response.submission.responses.q3.selectedOptionId = "D";
  const saved = await request(path + "/submit", response);
  assert.equal(saved.summary.score, 2);
  assert.equal((await request(path + "/submit", response)).folderName, saved.folderName);
  assert.deepEqual(saved.questions.sections.flatMap(s => s.questions.map(q => q.questionId)),
    set.sections.flatMap(s => s.questions.map(q => q.questionId)));
  assert.equal((await request("/overview")).totals.submissions, 1);
});

test("whole-shift changes need confirmation and reject stale batches without partial writes", async (t) => {
  const { request, options, generate } = await bank(t);
  const old = await request("/overview");
  assert.doesNotMatch(JSON.stringify(old), /Prompt|solution|q6|correct_option|Private/);
  assert.equal(old.totals.available, 3);
  const change = { id: "demo", from: "practice", to: "reserved" };
  const targets = [{ cycle: "2025", from: 60, to: 55 }];
  const update = { confirmed: true, changes: [change], targets };
  await request("/allocate", { ...update, confirmed: false }, 400);
  await request("/allocate", { ...update, targets: [{ ...targets[0], to: 101 }] }, 400);
  await request("/allocate", { ...update, changes: [change, { ...change, id: "hold" }] }, 409);
  assert.deepEqual(await request("/overview"), old);
  const set = await generate(1);
  const saved = await request("/allocate", update);
  assert.equal(saved.targets.find(r => r.cycle === "2025").practice_percent, 55);
  assert.equal(saved.totals.available, 0);
  assert.equal((await options()).available, 0);
  await request("/demo/start", settings, 404);
  await request("/attempts/" + set.bankAttemptId + "/assets/diagram", null, 404);
  await request("/attempts/" + set.bankAttemptId + "/submit", submission(set), 409);
});

test("original access requires complete verified papers, locks grading and keeps reservations", async (t) => {
  const { db, request, api, options } = await bank(t);
  const confirm = { confirmed: true };
  await request("/demo/original", confirm, 409);
  await request("/protected/original", confirm, 409);
  db.exec(`
    UPDATE papers SET completeness_status='verified', duration_minutes=60, positive_marks=3,
      negative_marks=1 WHERE id='protected';
    INSERT INTO paper_sections(id,paper_id,position,name,subject,total_questions)
      VALUES ('original','protected',1,'Math','Math',1);
    UPDATE questions SET question_number=1,section_question_number=1,section_id='original',
      validation_status='verified' WHERE id='q6';
    INSERT INTO validation_issues(id,question_id,issue_type,description) VALUES ('issue','q6','test','review');
  `);
  await request("/protected/original", confirm, 409);
  db.exec("UPDATE validation_issues SET status='resolved'");
  const row = (await request("/overview")).papers.find(p => p.id === "protected");
  assert.equal(row.original_ready, true);
  assert.equal(row.available, 0);
  await request("/protected/original", {}, 400);
  await request("/protected/start", settings, 404);
  const set = await request("/protected/original", confirm, 201);
  assert.doesNotMatch(JSON.stringify(set), /correctOption|answerKey|solution/);
  assert.equal(set.mode, "mock");
  assert.equal(set.marking.correct, 3);
  assert.equal(set.timer.type, "strict");
  const url = "/attempts/" + set.bankAttemptId;
  assert.equal((await fetch(api + set.sections[0].questions[0].images[0])).status, 200);
  await request(url + "/assets/diagram", null, 404);
  await request(url + "/submit", { ...submission(set), penalty: 0 }, 409);
  const result = await request(url + "/submit", submission(set));
  assert.equal(result.summary.unattempted, 1);
  assert.equal((await options()).available, 3);
  const meta = (await request("/overview")).papers.find(p => p.id === "protected");
  assert.equal(meta.usage_type, "reserved");
  assert.equal(meta.original_starts, 1);
});
