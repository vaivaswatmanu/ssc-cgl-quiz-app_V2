const path = require("node:path");
const fs = require("node:fs");
const { createHash } = require("node:crypto");
const { adaptV2, practiceSettings } = require("../../shared/pyq.mjs");

class BankError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

// If one member of a passage is unavailable, exclude that whole group.
const eligible = `WITH eligible AS (
  SELECT q.* FROM practice_questions q
  WHERE q.passage_id IS NULL OR NOT EXISTS (
    SELECT 1 FROM questions member
    WHERE member.passage_id=q.passage_id
      AND NOT EXISTS (SELECT 1 FROM practice_questions ok WHERE ok.id=member.id)
  )
)`;

function listPapers(db) {
  return db
    .prepare(
      `${eligible}
    SELECT p.id, p.exam, p.tier, p.exam_date, p.exam_year, p.shift, p.shift_label,
           p.language, p.usage_type, p.completeness_status, p.total_questions,
           p.duration_minutes, p.positive_marks, p.negative_marks,
           (SELECT count(*) FROM eligible q WHERE q.paper_id=p.id) AS available,
            (SELECT count(*) FROM paper_attempts a WHERE a.paper_id=p.id) AS starts,
           (SELECT count(DISTINCT i.attempt_id) FROM custom_items i
              JOIN questions q ON q.id=i.question_id WHERE q.paper_id=p.id) AS custom_starts,
           (SELECT count(*) FROM paper_attempts a WHERE a.paper_id=p.id AND a.kind='original') AS original_starts,
           (SELECT count(*) FROM questions q WHERE q.paper_id=p.id) AS imported
    FROM papers p ORDER BY p.exam_date DESC, p.shift, p.id
  `,
    )
    .all()
    .map((p) => ({ ...p, original_ready: originalReady(db, p) }));
}

// Only a reviewed, complete source with its own scoring and timing can be an original.
function originalReady(db, p) {
  if (!["practice", "reserved"].includes(p.usage_type) ||
      p.completeness_status !== "verified" || !p.total_questions || p.imported !== p.total_questions ||
      !p.duration_minutes || p.duration_minutes > 1440 || !p.positive_marks || p.negative_marks == null ||
      (p.usage_type === "practice" && p.available !== p.total_questions)) return false;
  const rows = db.prepare(`
    SELECT q.question_number, q.section_question_number, q.section_id, s.position,
           s.total_questions AS expected, q.validation_status, q.subject, q.correct_option,
           q.answer_key_status, q.marks, q.negative_marks,
           (SELECT count(*) FROM options o WHERE o.question_id=q.id) AS choices,
           EXISTS(SELECT 1 FROM validation_issues i WHERE i.question_id=q.id AND i.status='open') AS issue
    FROM questions q JOIN paper_sections s ON s.id=q.section_id AND s.paper_id=q.paper_id
    WHERE q.paper_id=? ORDER BY q.question_number`).all(p.id);
  const sections = new Map();
  for (const [index, q] of rows.entries()) {
    const count = (sections.get(q.section_id) || 0) + 1;
    sections.set(q.section_id, count);
    if (q.position !== sections.size || q.question_number !== index + 1 ||
        (q.section_question_number != null && q.section_question_number !== count) ||
        !q.subject || q.validation_status !== "verified" || q.issue || !q.correct_option ||
        q.choices !== 4 || !["publisher_key", "official_key", "independently_verified"].includes(q.answer_key_status) ||
        (q.marks != null && q.marks !== p.positive_marks) ||
        (q.negative_marks != null && q.negative_marks !== p.negative_marks)) return false;
  }
  return rows.length === p.total_questions &&
    rows.every((q) => q.expected == null || q.expected === sections.get(q.section_id)) &&
    sections.size === db.prepare("SELECT count(*) n FROM paper_sections WHERE paper_id=?").get(p.id).n;
}

function imagePath(root, file) {
  const unavailable = new BankError(
    409,
    "A required image is missing or invalid. Check the bank assets.",
  );
  if (!/^assets\/(?:[a-zA-Z0-9_-]+\/)+[a-zA-Z0-9_-]+\.png$/.test(file)) throw unavailable;
  const target = path.resolve(root, file.slice("assets/".length));
  try {
    if (
      fs.realpathSync(root) !== path.resolve(root) ||
      fs.realpathSync(target) !== target ||
      !fs.statSync(target).isFile()
    )
      throw unavailable;
  } catch {
    throw unavailable;
  }
  return target;
}

function readImage(db, root, attemptId, assetId) {
  const row = db
    .prepare(
      `${eligible}
    SELECT a.file_path FROM question_assets a
      JOIN question_starts i ON i.question_id=a.question_id
      JOIN bank_attempts t ON t.attempt_id=i.attempt_id
      JOIN questions q ON q.id=i.question_id
    WHERE t.attempt_id=? AND t.status IN ('started','submitted') AND a.id=?
      AND ((t.kind='original' AND t.paper_id=q.paper_id)
           OR EXISTS (SELECT 1 FROM eligible e WHERE e.id=q.id))
  `,
    )
    .get(attemptId, assetId);
  if (!row) throw new BankError(404, "Image unavailable.");
  return fs.readFileSync(imagePath(root, row.file_path));
}

function buildTest(db, root, paperId, attemptId, settings) {
  const paper = db
    .prepare(
      `
    SELECT id, exam, tier, exam_date, shift_label, language FROM papers
    WHERE id=? AND usage_type='practice'
  `,
    )
    .get(paperId);
  if (!paper) throw new BankError(404, "Paper unavailable for practice.");
  const questions = db
    .prepare(
      `${eligible}
    SELECT q.id, q.section_id, q.subject, q.question_number, q.question, q.correct_option,
           q.solution, q.answer_key_status, q.passage_id
    FROM eligible q JOIN paper_sections s ON s.id=q.section_id AND s.paper_id=q.paper_id
    WHERE q.paper_id=? ORDER BY s.position, q.section_question_number, q.question_number
  `,
    )
    .all(paperId);
  if (!questions.length) throw new BankError(409, "No questions are available for practice.");

  return assemble(db, root, paper, questions, attemptId, settings, "practice");
}

function buildOriginal(db, root, paperId, attemptId, provided) {
  const meta = listPapers(db).find((p) => p.id === paperId);
  if (!meta?.original_ready) throw new BankError(409, "This original paper is not ready.");
  const settings = practiceSettings(
    { type: "strict", mode: "test", durationMinutes: meta.duration_minutes },
    meta.positive_marks, meta.negative_marks,
  );
  if (provided && JSON.stringify(provided) !== JSON.stringify(settings))
    throw new BankError(409, "Original mock settings cannot be changed.");
  const questions = db.prepare("SELECT * FROM questions WHERE paper_id=? ORDER BY question_number").all(paperId);
  return assemble(db, root, meta, questions, attemptId, settings, "original");
}

function buildCustom(db, root, attemptId, settings) {
  const questions = db.prepare(`${eligible}
    SELECT q.id, q.paper_id, q.subject, q.question_number, q.question, q.correct_option,
           q.solution, q.answer_key_status, q.passage_id
    FROM custom_items i JOIN eligible q ON q.id=i.question_id
    WHERE i.attempt_id=? ORDER BY i.position`).all(attemptId);
  if (!questions.length) throw new BankError(409, "This practice set is no longer available.");
  // Combine the same subject across shifts into one engine section.
  for (const q of questions) q.section_id = q.subject;
  const paper = { id: "custom-" + attemptId, exam: "SSC", title: "Custom PYQ practice" };
  return assemble(db, root, paper, questions, attemptId, settings, "custom");
}

function assemble(db, root, metadata, questions, attemptId, settings, kind) {
  const paper = { ...metadata };
  const choices = db.prepare(
    "SELECT option_number, option_text, image_path FROM options WHERE question_id=? ORDER BY option_number",
  );
  const assets = db.prepare(
    "SELECT id, file_path, asset_type FROM question_assets WHERE question_id=? ORDER BY display_order, id",
  );
  const passage = db.prepare("SELECT id, content FROM passages WHERE id=? AND paper_id=?");
  const passages = new Map();
  const imageUrls = new Map();
  for (const q of questions) {
    if (q.passage_id) passages.set(q.passage_id, passage.get(q.passage_id, q.paper_id ?? paper.id));
    const files = assets.all(q.id);
    for (const file of files) {
      imagePath(root, file.file_path);
      imageUrls.set(
        file.file_path,
        `/papers/attempts/${attemptId}/assets/${encodeURIComponent(file.id)}`,
      );
    }
    q.images = files
      .filter((a) => ["diagram", "question", "expression"].includes(a.asset_type))
      .map((a) => a.file_path);
    const options = choices.all(q.id);
    q.options = options.map((o) => o.option_text);
    q.option_images = options.map((o) => o.image_path);
  }
  paper.title ??= [paper.exam, paper.exam_date, paper.shift_label, kind === "original" ? "Original mock" : "Practice"]
    .filter(Boolean)
    .join(" · ");
  paper.exam = [paper.exam, paper.tier && "Tier " + paper.tier, paper.language]
    .filter(Boolean)
    .join(" · ");
  try {
    // The dedicated original path has already verified the source and allocation.
    const test = adaptV2(
      { paper: { id: paper.id, title: paper.title, exam: paper.exam }, questions, passages: [...passages.values()] },
      {
        settings,
        image(value) {
          if (!imageUrls.has(value)) throw new Error("Missing asset reference");
          return imageUrls.get(value);
        },
      },
    );
    if (kind === "original") test.mode = "mock";
    if (kind !== "practice") test.bankKind = kind;
    return { ...test, bankAttemptId: attemptId };
  } catch {
    throw new BankError(
      409,
      "Invalid question, option, image or shared passage. Check the imported paper.",
    );
  }
}

// The UUID and settings are part of the digest. This lets a restarted server
// reproduce the test at submission and refuse a changed question set.
function fingerprint(test) {
  return createHash("sha256").update(JSON.stringify(test)).digest("hex");
}

function withoutAnswers(test) {
  return {
    ...test,
    sections: test.sections.map((section) => ({
      ...section,
      questions: section.questions.map((question) => {
        const { questionId, questionText, sourceNumber, images, options, passage } = question;
        return { questionId, questionText, sourceNumber, images, options, passage };
      }),
    })),
  };
}

module.exports = { BankError, eligible, buildCustom, buildOriginal, listPapers, readImage, buildTest, fingerprint, withoutAnswers };
