const express = require("express");
const { randomUUID } = require("node:crypto");
const { practiceSettings } = require("../../shared/pyq.mjs");
const { calculateResult } = require("../../shared/scoring.mjs");
const { readAttempt, saveAttempt } = require("../utils/fileStore");
const {
  BankError,
  listPapers,
  buildTest,
  buildCustom,
  buildOriginal,
  withoutAnswers,
  fingerprint,
  readImage,
} = require("../services/questionBank");

const { preview, draw } = require("../services/customPractice");
const { overview, allocate } = require("../services/reservations");
const { analytics, revision } = require("../services/analytics");

function settings(body) {
  try {
    if (
      ![body.positive, body.penalty].every((n) => Number.isFinite(n) && Number(n.toFixed(2)) === n)
    ) {
      throw new Error("Invalid marks");
    }
    return practiceSettings(body.timer, body.positive, body.penalty);
  } catch {
    throw new BankError(400, "Check the timer, marks and penalty.");
  }
}

function count(value) {
  if (!Number.isSafeInteger(value) || value < 0)
    throw new BankError(400, "Invalid timing or count.");
  return value;
}

function grade(test, input) {
  const fields = input?.responses;
  const questions = test.sections.flatMap((s) => s.questions);
  if (!fields || Object.keys(fields).length !== questions.length)
    throw new BankError(400, "Incomplete response set.");
  const responses = Object.fromEntries(
    questions.map(({ questionId, options }) => {
      const r = fields[questionId];
      if (
        !r ||
        (r.selectedOptionId !== null && !options.some((o) => o.id === r.selectedOptionId))
      ) {
        throw new BankError(400, "Invalid response.");
      }
      return [
        questionId,
        {
          questionId,
          selectedOptionId: r.selectedOptionId,
          markedForReview: !!r.markedForReview,
          visited: !!r.visited,
          visitCount: count(r.visitCount),
          timeSpentSeconds: count(r.timeSpentSeconds),
        },
      ];
    }),
  );
  const summary = calculateResult(test, responses);
  const totalTimeSeconds = summary.sectionResults.reduce(
    (total, s) => total + s.timeSpentSeconds,
    0,
  );
  const sectionTimings = {};
  if (test.timer.mode === "sectional") {
    for (const s of summary.sectionResults) {
      const timing = input.sectionTimings?.[s.sectionId];
      if (!timing || !Number.isFinite(Date.parse(timing.submittedAt)))
        throw new BankError(400, "Invalid section timing.");
      sectionTimings[s.sectionId] = {
        sectionId: s.sectionId,
        sectionName: s.sectionName,
        timeTakenSeconds: s.timeSpentSeconds,
        timeLimitSeconds:
          test.timer.type === "strict" ? Math.round(test.timer.durationMinutes * 60) : 0,
        autoSubmitted: !!timing.autoSubmitted,
        submittedAt: new Date(timing.submittedAt).toISOString(),
      };
    }
  }
  const submission = {
    testId: test.testId,
    testName: test.testName,
    subject: test.subject,
    mode: test.mode,
    submittedAt: new Date().toISOString(),
    totalTimeSeconds,
    timerType: test.timer.type,
    timerMode: test.timer.mode,
    autoSubmitted: !!input.autoSubmitted,
    pauseCount: count(input.pauseCount),
    totalPausedSeconds: count(input.totalPausedSeconds),
    sectionTimings,
    responses,
  };
  return { questions: test, submission, summary };
}

function submit(db, assets, attemptId, body) {
  const row = db.prepare("SELECT * FROM bank_attempts WHERE attempt_id=?").get(attemptId);
  if (!row || row.status === "abandoned") throw new BankError(404, "Attempt unavailable.");
  const config = settings(body);
  const test = row.kind === "custom"
    ? buildCustom(db, assets, attemptId, config)
    : row.kind === "original"
      ? buildOriginal(db, assets, row.paper_id, attemptId, config)
      : buildTest(db, assets, row.paper_id, attemptId, config);
  if (row.id !== fingerprint(test))
    throw new BankError(409, "The paper or settings changed. Cannot score a different test.");
  if (row.status === "submitted") {
    // Retrying after a lost response must never create another history entry.
    const saved = readAttempt(test.mode, row.attempt_folder);
    if (saved?.questions.bankAttemptId !== attemptId)
      throw new BankError(409, "This attempt has already ended.");
    return saved;
  }
  const result = grade(test, body.submission);
  const { folderName } = saveAttempt(result);
  const table = row.kind === "custom" ? "custom_attempts" : "paper_attempts";
  db.prepare(
    `UPDATE ${table} SET status='submitted',submitted_at=?,attempt_folder=?
    WHERE attempt_id=? AND status='started'`,
  ).run(result.submission.submittedAt, folderName, attemptId);
  return { ...result, folderName };
}

module.exports = function papers({ database, assets }) {
  const router = express.Router();
  let db;
  router.use((req, res, next) => {
    res.set("Cache-Control", "no-store");
    if (!db) {
      const Database = require("better-sqlite3");
      db = new Database(database, { fileMustExist: true });
      db.pragma("foreign_keys = ON");
    }
    next();
  });
  for (const name of ["id", "attemptId", "assetId"]) {
    router.param(name, (req, res, next, value) => {
      if (!/^[a-zA-Z0-9_-]{1,180}$/.test(value)) throw new BankError(400, "Invalid ID.");
      next();
    });
  }
  router.get("/", (req, res) => res.json(listPapers(db)));
  router.get("/overview", (req, res) => res.json(db.transaction(() => overview(db))()));
  router.get("/analytics", (req, res) =>
    res.json(db.transaction(() => analytics(db, req.query.subject))()));
  router.post("/allocate", (req, res) => {
    res.json(db.transaction(() => allocate(db, req.body)).immediate());
  });
  router.post("/custom/options", (req, res) => {
    res.json(preview(db, req.body?.filters));
  });
  // Start routes are distinct. Practice requests cannot opt into original access.
  router.post("/custom/generate", (req, res) => {
    const test = db.transaction(() => {
      const config = settings(req.body);
      const ids = Object.hasOwn(req.body, "revision")
        ? revision(db, req.body.revision, req.body.count)
        : draw(db, req.body.filters, req.body.count);
      const uuid = randomUUID();
      db.prepare("INSERT INTO custom_attempts(id,attempt_id,started_at) VALUES (?,?,?)")
        .run(uuid, uuid, new Date().toISOString());
      const insert = db.prepare("INSERT INTO custom_items(attempt_id,position,question_id) VALUES (?,?,?)");
      ids.forEach((id, i) => insert.run(uuid, i+1, id));
      const snapshot = buildCustom(db, assets, uuid, config);
      db.prepare("UPDATE custom_attempts SET id=? WHERE attempt_id=?").run(fingerprint(snapshot), uuid);
      return withoutAnswers(snapshot);
    }).immediate();
    res.status(201).json(test);
  });

  function startShift(req, res, original) {
    const test = db.transaction(() => {
      const uuid = randomUUID();
      const snapshot = original
        ? buildOriginal(db, assets, req.params.id, uuid)
        : buildTest(db, assets, req.params.id, uuid, settings(req.body));
      db.prepare("INSERT INTO paper_attempts(id,paper_id,attempt_id,started_at,kind) VALUES (?,?,?,?,?)")
        .run(fingerprint(snapshot), req.params.id, uuid, new Date().toISOString(), original ? "original" : "practice");
      const record = db.prepare("INSERT INTO paper_items(attempt_id,question_id) VALUES (?,?)");
      for (const section of snapshot.sections)
        for (const q of section.questions) record.run(uuid, q.questionId);
      return withoutAnswers(snapshot);
    }).immediate();
    res.status(201).json(test);
  }
  router.post("/:id/start", (req, res) => startShift(req, res, false));
  router.post("/:id/original", (req, res) => {
    if (req.body?.confirmed !== true) throw new BankError(400, "Confirm the original mock start.");
    startShift(req, res, true);
  });
  router.get("/attempts/:attemptId/assets/:assetId", (req, res) => {
    const image = readImage(db, assets, req.params.attemptId, req.params.assetId);
    res.set("X-Content-Type-Options", "nosniff").type("png").send(image);
  });
  router.post("/attempts/:attemptId/submit", (req, res) => {
    res.json(db.transaction(() => submit(db, assets, req.params.attemptId, req.body)).immediate());
  });
  router.post("/attempts/:attemptId/abandon", (req, res) => {
    const row = db.prepare("SELECT kind FROM bank_attempts WHERE attempt_id=?").get(req.params.attemptId);
    const table = row?.kind === "custom" ? "custom_attempts" : "paper_attempts";
    db.prepare(`UPDATE ${table} SET status='abandoned' WHERE attempt_id=? AND status='started'`)
      .run(req.params.attemptId);
    res.sendStatus(204);
  });
  router.use((error, req, res, next) => {
    if (res.headersSent) return next(error);
    if (error instanceof BankError)
      return res.status(error.status).json({ message: error.message });
    console.error("Question bank unavailable", error.code || error.name);
    res
      .status(503)
      .json({ message: "Could not access the local bank. Check the database and server setup." });
  });
  router.close = () => db?.close();
  return router;
};
