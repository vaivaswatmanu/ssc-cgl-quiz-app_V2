/** Run in installed Chrome against private scratch history and an isolated bank. */
const assert = require("node:assert/strict");
const path = require("node:path");
const { createRequire } = require("node:module");
const { chromium } = require("playwright-core");
const { setup } = require("./phase5-fixture.cjs");
const { eligible } = require("../server/services/questionBank");
const real = process.argv.includes("--approved-shift");

async function run() {
  const { db, api, root, dir, close } = await setup(real);
  const vite = createRequire(path.join(root, "client/package.json"))("vite");
  let ui, browser;
  try {
    const id = real ? "CGL-T1-2024-09-09-S1-EN" : "demo";
    const size = real ? 99 : 3;
    const keys = db
      .prepare(
        "SELECT correct_option FROM practice_questions WHERE paper_id=? ORDER BY question_number",
      )
      .all(id);
    assert.equal(keys.length, size);
    ui = await vite.createServer({
      root: path.join(root, "client"),
      define: { "import.meta.env.VITE_API_BASE_URL": JSON.stringify(api) },
      server: { host: "127.0.0.1", port: 0, hmr: false },
    });
    await ui.listen();
    browser = await chromium.launch({
      channel: process.env.SSC_BROWSER || "chrome",
      headless: true,
    });
    const page = await browser.newPage({ viewport: { width: 1280, height: 850 } });
    page.setDefaultTimeout(9000);
    const errors = [];
    page.on("pageerror", (err) => errors.push(err.message));
    page.on("dialog", (d) => d.accept());
    const button = (name) => page.getByRole("button", { name, exact: true });
    const click = (name) => button(name).click();
    const text = (value) => page.getByText(value, { exact: true }).first().waitFor();
    const mobile = async () => {
      await page.setViewportSize({ width: 390, height: 844 });
      assert.ok(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
        "mobile overflow",
      );
      await page.setViewportSize({ width: 1280, height: 850 });
    };
    await page.goto(ui.resolvedUrls.local[0]);
    await click("PYQ Practice");
    await page.locator(".bank-select select").selectOption(id);
    await text(`${size} of ${real ? 100 : 5} questions available`);
    await mobile();
    await page.screenshot({ path: path.join(dir, "picker.png") });
    const start = page.waitForResponse((r) => r.url().endsWith("/start"));
    await click("Start practice");
    const response = await start;
    assert.equal(response.status(), 201);
    const test = await response.json();
    assert.doesNotMatch(JSON.stringify(test), /correctOptionId|answerKeyStatus|solution/);
    const all = test.sections.flatMap((s) => s.questions);
    assert.equal(all.length, size);
    if (real) {
      assert.equal(all.at(-1).sourceNumber, 100);
      assert.ok(!all.some((q) => q.sourceNumber === 99));
    }
    const options = page.locator(".option-btn");
    await options.nth(keys[0].correct_option - 1).click();
    await click("Mark for Review");
    await click("Pause");
    assert.ok(await options.first().isDisabled());
    await page.waitForTimeout(1100);
    await click("Resume");
    await click("Save & Next");
    await options.nth(keys[1].correct_option % 4).click();
    await click("Clear Response");
    assert.equal(await page.locator(".option-btn.selected").count(), 0);
    await options.nth(keys[1].correct_option % 4).click();
    const palette = page.locator(".palette-btn");
    await palette.nth(all.findIndex((q) => q.passage)).click();
    await page.locator(".pyq-passage").waitFor();
    await palette.nth(all.findIndex((q) => q.options.some((o) => o.image))).click();
    await page.locator(".option-btn img").first().waitFor();
    await mobile();
    await page.waitForTimeout(1200);
    // Lose the first HTTP response after the server has already saved the files.
    await page.route(
      "**/submit",
      async (route) => {
        const saved = await route.fetch();
        assert.equal(saved.status(), 200);
        await route.abort();
      },
      { times: 1 },
    );
    await click("Submit Test");
    await click("Retry submission");
    await text("Result Dashboard");
    await text(`1.5/${size * 2}`);
    const submissions = db
      .prepare(
        "SELECT attempt_folder FROM paper_attempts WHERE attempt_id=? AND status='submitted'",
      )
      .all(test.bankAttemptId);
    assert.equal(submissions.length, 1);
    const history = await (await fetch(api + "/attempts?mode=mock")).json();
    assert.equal(history.data.length, 1);
    const saved = (await (await fetch(api + "/attempts/mock/" + history.data[0].folderName)).json())
      .data;
    assert.equal(saved.submission.pauseCount, 1);
    assert.ok(saved.submission.totalPausedSeconds >= 1);
    assert.ok(saved.submission.totalTimeSeconds >= 1);
    assert.equal(saved.submission.autoSubmitted, false);
    assert.equal(saved.summary.correct, 1);
    assert.equal(saved.summary.wrong, 1);
    await click("Review Answers");
    const review = async () => {
      await text("Answer Review");
      assert.equal(await page.locator(".review-question-card").count(), size);
      assert.equal(await page.locator(".correct-option").count(), size);
      assert.equal(await page.locator(".wrong-option").count(), 1);
      await page.waitForFunction(() =>
        [...document.images].every((i) => i.complete && i.naturalWidth > 0),
      );
      assert.equal(await page.locator(".image-missing").count(), 0);
      assert.equal(await page.locator(".pyq-image").count(), real ? 57 : 2);
      assert.equal(await page.locator(".pyq-passage").count(), real ? 5 : 2);
    };
    await review();
    await mobile();
    await click("Back to Home");
    await click("Mock Tests");
    await click("Mock History");
    await click("Open");
    await click("Review Answers");
    await review();
    await click("Back to Home");

    // Legacy manual sectional submission and previous-section lock.
    await click("Mock Tests");
    await click("Load Sample Mock");
    await page.locator(".timer-config-box select").first().selectOption("strict");
    await page.locator(".timer-config-box select").last().selectOption("sectional");
    await click("Start Mock");
    await click("Submit Section");
    assert.ok(await button("Previous").isDisabled());
    assert.ok(await page.locator(".section-tabs button").first().isDisabled());
    while (await button("Submit Section").count()) await click("Submit Section");
    await click("Submit Final Section");
    await text("Result Dashboard");
    assert.equal(await page.locator(".submit-type-badge.auto").count(), 0);
    await page.getByText(/Saved successfully/).waitFor();
    await click("Back to Home");
    if (!real) {
      await click("PYQ Practice");
      await page.locator(".bank-settings select").selectOption("sectional");
      await page.locator('input[name="minutes"]').fill("0.1");
      await click("Start practice");
      await click("Save & Next");
      await options.nth(2).click();
      await page.locator(".section-tabs button.completed").waitFor();
      assert.ok(await button("Previous").isDisabled());
      await click("Submit Final Section");
      await text("Result Dashboard");
      assert.equal(await page.locator(".submit-type-badge.auto").count(), 1);
      assert.equal(await page.locator(".submit-type-badge.manual").count(), 1);
      await text("No");
      await click("Back to Home");
    }
    await click("Load Sample Quiz");
    await page.locator(".timer-config-box select").first().selectOption("strict");
    await page.locator(".timer-config-box input").fill("0.1");
    await click("Start Quiz");
    await options.first().click();
    await click("Save & Next");
    await text("Result Dashboard");
    await text("Yes");
    await page.getByText(/Saved successfully/).waitFor();
    await click("Back to Home");

    // Exercise Phase 7 only in this isolated copy, after all legacy checks.
    if (!real) {
      db.exec(`
        INSERT INTO topics VALUES ('t','English','Language',NULL), ('v','English','Verbs','t');
        UPDATE questions SET topic_id='v', difficulty='easy',difficulty_source='ai_estimate' WHERE subject='English';
        UPDATE papers SET exam_year=2025 WHERE id='hold';
        UPDATE papers SET completeness_status='verified', duration_minutes=60,
          positive_marks=2, negative_marks=0.5 WHERE id='protected';
        INSERT INTO paper_sections(id,paper_id,position,name,subject) VALUES
          ('original','protected',1,'Math','Math');
        UPDATE questions SET question_number=1,section_question_number=1,section_id='original',
          validation_status='verified' WHERE id='q6';
      `);
    }
    await click("PYQ Practice");
    await click("Custom practice");
    const select = (name, value) => page.getByRole("combobox", { name, exact: true }).selectOption(value);
    // More than one shift may be allocated to practice in the copied bank.
    const poolSize = db.prepare(`${eligible} SELECT count(*) AS n FROM eligible`).get().n;
    assert.ok(poolSize >= size);
    await text(poolSize + " eligible questions");
    await mobile();
    await page.screenshot({ path: path.join(dir, "custom.png"), fullPage: true });
    if (real) {
      const tagged = db.prepare(`${eligible}
        SELECT count(*) AS n FROM eligible q JOIN topics t ON t.id=q.topic_id
        WHERE q.subject='English Comprehension' AND t.name='Synonyms' AND q.difficulty='easy'
      `).get().n;
      if (tagged) {
        await select("Subject", "English Comprehension");
        await select("Topic", { label: "Vocabulary" });
        await select("Subtopic", { label: "Synonyms" });
        await select("Difficulty", "easy");
        await text(tagged + " eligible questions");
        await click("Reset filters");
        await text(poolSize + " eligible questions");
      }
      const english = db.prepare(`${eligible}
        SELECT count(*) AS n FROM eligible q JOIN papers p ON p.id=q.paper_id
        WHERE q.subject='English Comprehension' AND substr(p.exam_date,1,4)='2024'`).get().n;
      assert.ok(english >= 25);
      await select("Year basis", "date");
      await select("From year", "2024");
      await select("To year", "2024");
      await select("Subject", "English Comprehension");
      await text(english + " eligible questions");
      await page.getByLabel("Question count").fill("10");
    } else {
      await page.getByText(/2 AI estimates/).waitFor();
      await select("Subject", "English");
      await select("Topic", "t");
      await select("Subtopic", "v");
      await select("Difficulty", "easy");
      await text("2 eligible questions");
      await page.getByLabel("Question count").fill("1");
      assert.ok(await button("Start custom practice").isDisabled());
      await click("Use 2 questions");
    }
    const draw = page.waitForResponse((r) => r.url().endsWith("/custom/generate"));
    await click("Start custom practice");
    const set = await (await draw).json();
    assert.equal(set.sections[0].questions.length, real ? 10 : 2);
    assert.equal(set.mode, "quiz");
    await options.first().click();
    await click("Submit Test");
    await text("Result Dashboard");
    await click("Review Answers");
    await text("Answer Review");
    assert.equal(await page.locator(".review-question-card").count(), real ? 10 : 2);
    await click("Back to Home");
    await click("Analytics");
    await text("Your progress");
    await mobile();
    await page.screenshot({ path: path.join(dir, "analytics.png"), fullPage: true });
    await select("Breakdown", "Subtopics");
    await page.locator(".area-link").first().click();
    await page.locator(".topic-builder").waitFor();
    await mobile();
    await click("Close");
    await click("Compare mocks");
    await page.locator(".compare-table").waitFor();
    await mobile();
    await click("Revision");
    await page.locator(".revision-entry").first().locator("summary").click();
    await mobile();
    await page.screenshot({ path: path.join(dir, "revision.png"), fullPage: true });
    const revision = page.waitForResponse(r => r.url().endsWith("/custom/generate"));
    await click("Start personalised practice");
    const personalised = await (await revision).json();
    assert.ok(personalised.sections.length);
    assert.doesNotMatch(JSON.stringify(personalised), /correctOptionId|solution|answerKeyStatus/);
    await options.first().click();
    await click("Submit Test");
    await text("Result Dashboard");
    await click("Back to Home");
    await click("PYQ Practice");
    await click("Original mocks");
    await mobile();
    if (real) {
      await select("Date", "2024-09-09");
      await select("Shift", "Shift 1");
      assert.ok(await button("Unavailable").isDisabled());
    } else {
      await select("Allocation", "reserved");
      await click("Start original mock");
      await text("Prompt 6");
      await click("Submit Test");
      await text("Result Dashboard");
      await click("Back to Home");
      await click("PYQ Practice");
    }
    await click("Manage bank");
    await mobile();
    await page.screenshot({ path: path.join(dir, "manage.png"), fullPage: true });
    if (!real) {
      const hold = page.locator(".paper-row").filter({ hasText: "Cycle 2025" }).locator("select");
      await click("Suggest allocations");
      assert.equal(await hold.inputValue(), "practice");
      await page.locator(".targets input").nth(1).fill("0");
      await click("Suggest allocations");
      assert.equal(await hold.inputValue(), "reserved");
      assert.equal(db.prepare("SELECT usage_type FROM papers WHERE id='hold'").get().usage_type, "unassigned");
      await click("Discard draft");
      assert.equal(await hold.inputValue(), "unassigned");
      await page.locator('.paper-row select').first().selectOption("reserved");
      await click("Review changes (1)");
      await text("Saved. The practice counts are up to date.");
      assert.equal(db.prepare("SELECT usage_type FROM papers WHERE id='demo'").get().usage_type, "reserved");
      await click("Shift practice");
      await text("No practice shifts. Review imported shifts in Manage bank.");
    }
    assert.deepEqual(errors, []);
    console.log("Browser regression passed", { size, reviewImages: real ? 57 : 2, dir });
  } finally {
    await browser?.close();
    await ui?.close();
    close();
  }
}
run().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
