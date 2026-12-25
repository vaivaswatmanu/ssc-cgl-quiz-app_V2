const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const { setup } = require("./phase5-fixture.cjs");
const { adaptV2, practiceSettings } = require("../shared/pyq.mjs");
const { initialSession, sessionReducer } = require("../client/src/utils/testSession.js");
const { calculateResult } = require("../client/src/utils/scoring.js");
const { validateTestJson } = require("../client/src/utils/validateTestJson.js");
const settings = {
  positive: 2,
  penalty: 0.5,
  timer: { type: "strict", mode: "test", durationMinutes: 1 },
};
const record = {
  id: "v2",
  subject: "English",
  question: "Test",
  correct_option: 4,
  options: ["X", "Y", "Z", "W"],
};
let fixture;
before(async () => {
  fixture = await setup();
});
after(() => fixture?.close());
function request(path, body) {
  return fetch(
    fixture.api + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
}

test("legacy quizzes and mock tests still validate and score", () => {
  for (const name of ["quiz", "mock"]) {
    const data = require(`../client/src/sample-data/sample-${name}.json`);
    assert.deepEqual(validateTestJson(data), []);
    const qs = data.sections.flatMap((s) => s.questions);
    const answers = Object.fromEntries(
      qs.map((q) => [q.questionId, { selectedOptionId: q.correctOptionId }]),
    );
    assert.equal(calculateResult(data, answers).score, qs.length * 2);
    assert.equal(calculateResult(data, {}).unattempted, qs.length);
  }
});

test("V2 converts positions once, preserves order and rejects invalid or unavailable content", () => {
  const test = adaptV2([{ ...record, marks: 3, negative_marks: 0.25 }]);
  assert.equal(test.marking.wrong, -0.25);
  assert.equal(test.sections[0].questions[0].correctOptionId, "D");
  assert.equal(calculateResult(test, { v2: { selectedOptionId: "C" } }).score, -0.25);
  for (const value of [0, 5, "1", null, 1.5])
    assert.throws(() => adaptV2([{ ...record, correct_option: value }]));
  assert.throws(() => adaptV2([record, record]));
  assert.throws(() => adaptV2([{ ...record, passage_id: "unknown" }]));
  assert.throws(() => adaptV2([{ ...record, images: ["https://invalid.example/test"] }]));
  assert.throws(() => adaptV2([{ ...record, validation_status: "needs_review" }]));
  assert.throws(() => practiceSettings(settings.timer, 2, -0.5));
  const image = "data:image/png;base64,AAAA";
  const q = adaptV2([
    {
      ...record,
      question: null,
      images: [image],
      options: [null, "a", "b", "c"],
      option_images: [image, null, null, null],
    },
  ]).sections[0].questions[0];
  assert.equal(q.options[0].image, image);
  assert.deepEqual(q.images, [image]);
});

function timedMock() {
  return adaptV2({
    questions: [record, { ...record, id: "second", subject: "Math" }],
    timer: { type: "strict", mode: "sectional", durationMinutes: 0.1 },
  });
}

test("paused time, locked sections, manual finish and response timing", () => {
  let s = initialSession(timedMock(), 0);
  function act(type, now, args = {}) {
    s = sessionReducer(s, { type, now, ...args });
  }
  act("pause", 1200);
  act("tick", 9100);
  assert.equal(s.elapsed, 1);
  act("resume", 9200);
  act("finish", 11000);
  act("move", 12000, { section: 0, index: 0 });
  assert.equal(s.section, 1);
  act("select", 12500, { value: "B" });
  act("finish", 13000);
  assert.equal(s.submission.autoSubmitted, false);
  assert.equal(s.submission.totalPausedSeconds, 8);
  assert.equal(s.submission.totalTimeSeconds, 5);
  assert.equal(s.responses.v2.timeSpentSeconds, 3);
  assert.equal(s.responses.second.timeSpentSeconds, 2);
  assert.equal(s.responses.second.selectedOptionId, "B");
  assert.equal(s.sectionTimings.English.autoSubmitted, false);
  assert.equal(s.sectionTimings.Math.autoSubmitted, false);
});

test("late tick accounts for both sections and ignores stale clicks", () => {
  let s = initialSession(timedMock(), 0);
  s = sessionReducer(s, { type: "select", value: "A", now: 6100 });
  assert.equal(s.responses.second.selectedOptionId, null);
  s = sessionReducer(s, { type: "tick", now: 20000 });
  assert.equal(s.submission.totalTimeSeconds, 12);
  assert.equal(s.submission.autoSubmitted, true);
  assert.equal(s.sectionTimings.English.timeTakenSeconds, 6);
  assert.equal(s.sectionTimings.Math.timeTakenSeconds, 6);
});

test("only authorized practice starts reveal content, never keys, solutions or protected duplicates", async () => {
  const list = await (await request("/papers")).json();
  assert.ok(!JSON.stringify(list).includes("Prompt"));
  assert.equal(list.find((p) => p.id === "demo").available, 3);
  for (const id of ["protected", "hold", "unknown"])
    assert.equal((await request("/papers/" + id + "/start", settings)).status, 404);
  assert.equal((await request("/papers/demo/start", { ...settings, penalty: -1 })).status, 400);
  const start = await request("/papers/demo/start", settings);
  assert.equal(start.status, 201);
  const data = await start.json();
  assert.doesNotMatch(JSON.stringify(data), /correctOption|solution|answerKey|Prompt [4567]|\.png/);
  const questions = data.sections.flatMap((s) => s.questions);
  assert.deepEqual(
    questions.map((q) => q.questionId),
    ["q1", "q2", "q3"],
  );
  assert.equal(questions[0].passage.id, questions[1].passage.id);
  const image = questions[2].images[0];
  assert.equal((await request(image)).headers.get("content-type"), "image/png");
  assert.equal((await request(image.replace("diagram", "hidden"))).status, 404);
  const url = "/papers/attempts/" + data.bankAttemptId;
  await request(url + "/abandon", {});
  assert.equal((await request(image)).status, 404);
  assert.equal((await request(url + "/submit", settings)).status, 404);
  assert.equal(
    fixture.db
      .prepare("SELECT status FROM paper_attempts WHERE attempt_id=?")
      .get(data.bankAttemptId).status,
    "abandoned",
  );
});

test("authoritative scoring, retry and history with an image option", async () => {
  const data = await (await request("/papers/demo/start", settings)).json();
  const url = "/papers/attempts/" + data.bankAttemptId + "/submit";
  let s = initialSession(data, 0);
  for (const event of [
    { type: "select", value: "B", now: 500 },
    { type: "move", section: 1, index: 0, now: 2100 },
    { type: "select", value: "A", now: 3000 },
    { type: "finish", now: 5000 },
  ])
    s = sessionReducer(s, event);
  const input = { ...settings, submission: s.submission, score: 999 };
  assert.equal((await request(url, { ...input, positive: 10 })).status, 409);
  assert.equal((await request(url, { ...input, submission: { responses: {} } })).status, 400);
  const result = await (await request(url, input)).json();
  assert.equal(result.summary.score, 1.5);
  assert.equal(result.summary.unattempted, 1);
  assert.equal(result.submission.totalTimeSeconds, 5);
  assert.equal(result.questions.sections[1].questions[0].correctOptionId, "D");
  assert.equal((await (await request(url, input)).json()).folderName, result.folderName);
  const attempts = await (await request("/attempts?mode=mock")).json();
  assert.equal(attempts.data.length, 1);
  const saved = await (await request("/attempts/mock/" + result.folderName)).json();
  assert.deepEqual(saved.data.summary, result.summary);
  assert.equal(
    (await request(saved.data.questions.sections[1].questions[0].options[0].image)).status,
    200,
  );
});

test("missing and redirected assets stop exposure, incomplete passage groups stay hidden", async () => {
  const db = fixture.db;
  const count = () => db.prepare("SELECT count(*) n FROM paper_attempts").get().n;
  const before = count();
  const change = db.prepare("UPDATE question_assets SET file_path=? WHERE id='diagram'");
  for (const name of ["assets/demo/missing.png", "assets/../demo/q.png"]) {
    change.run(name);
    assert.equal((await request("/papers/demo/start", settings)).status, 409);
  }
  change.run("assets/demo/q.png");
  assert.equal(count(), before);
  db.exec("UPDATE questions SET validation_status='needs_review' WHERE id='q1'");
  const list = await (await request("/papers")).json();
  assert.equal(list.find((p) => p.id === "demo").available, 1);
});
