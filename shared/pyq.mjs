/** Adapt 1-based V2 records without changing the legacy JSON contract. */
const letters = ["A", "B", "C", "D"];
const hasText = (value) => typeof value === "string" && value.trim().length > 0;

function check(ok, message) {
  if (!ok) throw new Error(message);
}

export function practiceSettings(timer, positive, penalty) {
  check(
    Number.isFinite(positive) && positive > 0 && Number.isFinite(penalty) && penalty >= 0,
    "Enter positive marks and a non-negative penalty.",
  );
  check(
    ["none", "practice", "strict"].includes(timer?.type) &&
      ["test", "sectional"].includes(timer?.mode ?? "test"),
    "Invalid practice timer.",
  );
  const duration = timer.type === "none" ? 0 : timer.durationMinutes;
  check(
    timer.type === "none" || (Number.isFinite(duration) && duration >= 1 / 60 && duration <= 1440),
    "Timer must be between one second and one day.",
  );
  return {
    timer: {
      type: timer.type,
      mode: timer.type === "none" ? "test" : (timer.mode ?? "test"),
      durationMinutes: duration,
    },
    marking: { correct: positive, wrong: penalty === 0 ? 0 : -penalty, unattempted: 0 },
  };
}

export function isV2(input) {
  return Array.isArray(input) || (Array.isArray(input?.questions) && !input.sections);
}

function inlineImage(value) {
  check(
    typeof value === "string" && /^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(value),
    "Use inline PNG images for pasted JSON, or open the imported shift in PYQ Practice.",
  );
  return value;
}

export function adaptV2(input, { settings, image = inlineImage } = {}) {
  const data = Array.isArray(input) ? { questions: input } : input;
  const paper = data.paper ?? {};
  const first = data.questions[0];
  check(first && !data.sample_numbers, "Use a non-empty question set, not a sample export.");
  check(
    !paper.usage_type || paper.usage_type === "practice",
    "This paper is unavailable for practice.",
  );
  const config =
    settings ??
    practiceSettings(
      data.timer ?? { type: "none" },
      paper.positive_marks ?? first.marks ?? 2,
      paper.negative_marks ?? first.negative_marks ?? 0.5,
    );
  const passages = new Map();
  for (const p of data.passages ?? []) {
    check(hasText(p.id) && !passages.has(p.id) && hasText(p.content), "Invalid shared passage.");
    passages.set(p.id, { id: p.id, content: p.content });
  }
  const sections = new Map();
  const ids = new Set();
  for (const q of data.questions) {
    const label = "Question " + (q.question_number ?? ids.size + 1);
    check(
      hasText(q.id) && q.id !== "__proto__" && !ids.has(q.id) && hasText(q.subject),
      label + " needs a unique ID and subject.",
    );
    ids.add(q.id);
    check(
      !["needs_review", "rejected"].includes(q.validation_status) &&
        !["disputed", "cancelled"].includes(q.answer_key_status),
      label + " is not cleared for practice.",
    );
    check(
      Number.isInteger(q.correct_option) && q.correct_option >= 1 && q.correct_option <= 4,
      label + " requires a correct option from 1 to 4.",
    );
    check(
      (q.marks == null || q.marks === config.marking.correct) &&
        (q.negative_marks == null || q.negative_marks === -config.marking.wrong),
      "All questions must use the same marks and penalty.",
    );
    const optionImages = q.option_images ?? [null, null, null, null];
    check(
      Array.isArray(q.options) &&
        q.options.length === 4 &&
        Array.isArray(optionImages) &&
        optionImages.length === 4,
      label + " requires four choices.",
    );
    check(
      Array.isArray(q.images ?? []) &&
        (q.question == null || typeof q.question === "string") &&
        (hasText(q.question) || q.images?.length),
      label + " needs text or an image.",
    );
    check(
      q.solution == null || typeof q.solution === "string",
      label + " has an invalid solution.",
    );
    const passage = passages.get(q.passage_id);
    check(q.passage_id == null || passage, label + " references a missing passage.");
    const sectionId = q.section_id ?? q.subject;
    check(hasText(sectionId), label + " needs a section.");
    if (!sections.has(sectionId)) {
      sections.set(sectionId, { sectionId, sectionName: q.subject, questions: [] });
    }
    const section = sections.get(sectionId);
    check(section.sectionName === q.subject, label + " has a different subject from its section.");
    section.questions.push({
      questionId: q.id,
      sourceNumber: Number.isInteger(q.question_number) ? q.question_number : null,
      questionText: q.question ?? "",
      images: (q.images ?? []).map((value) => image(value)),
      passage,
      options: q.options.map((text, i) => {
        const src = optionImages[i] == null ? null : image(optionImages[i]);
        check(
          (text == null || typeof text === "string") && (hasText(text) || src),
          label + " has an empty or invalid option.",
        );
        return { id: letters[i], text: text ?? "", image: src };
      }),
      correctOptionId: letters[q.correct_option - 1],
      solution: q.solution ?? null,
      answerKeyStatus: typeof q.answer_key_status === "string" ? q.answer_key_status : "unverified",
    });
  }

  const mode = sections.size === 1 ? "quiz" : "mock";
  check(
    mode === "mock" || config.timer.mode !== "sectional",
    "Sectional timing requires multiple sections.",
  );
  const exam = paper.exam ?? first.exam ?? "SSC";
  const testName = paper.title ?? data.testName ?? "PYQ Practice";
  const testId = paper.id ?? data.testId ?? first.paper_id ?? "pyq-" + first.id;
  check([exam, testName, testId].every(hasText), "Invalid V2 test metadata.");
  return {
    testId,
    testName,
    exam,
    mode,
    subject: "pyq",
    ...config,
    sections: [...sections.values()],
  };
}
