const { once } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");
const root = path.resolve(__dirname, "..");
const Database = createRequire(path.join(root, "server/package.json"))("better-sqlite3");

const png = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
  "base64",
);

function synthetic(db, assets) {
  const migrations = path.join(root, "database/migrations");
  for (const file of fs.readdirSync(migrations).filter((s) => s.endsWith(".sql")).sort())
    db.exec(fs.readFileSync(path.join(migrations, file), "utf8"));
  db.exec(`
    INSERT INTO papers(id,exam,tier,usage_type,total_questions,exam_date) VALUES
      ('demo','CGL',1,'practice',5,'2024-01-01'), ('protected','CGL',1,'reserved',1,NULL),
      ('hold','CGL',1,'unassigned',1,NULL);
    INSERT INTO paper_sections(id,paper_id,position,name,subject) VALUES
      ('first','demo',1,'English','English'),('last','demo',2,'Math','Math');
    INSERT INTO passages(id,paper_id,content) VALUES ('pass','demo','Shared test passage');
  `);
  db.transaction(() => {
    for (const n of [4, 2, 1, 3, 5, 6, 7]) {
      const id = "q" + n;
      const paper = n === 6 ? "protected" : n === 7 ? "hold" : "demo";
      db.prepare(
        `INSERT INTO questions(id,paper_id,section_id,question_number,section_question_number,
          subject,passage_id,question,correct_option,validation_status,answer_key_status,solution,content_hash)
          VALUES (?,?,?,?,?,?,?,?,?,?,'publisher_key','Hidden solution',?)`,
      ).run(
        id,
        paper,
        n > 5 ? null : n < 3 ? "first" : "last",
        n,
        n < 3 ? n : n - 2,
        n < 3 ? "English" : "Math",
        n < 3 ? "pass" : null,
        n === 3 ? null : "Prompt " + n,
        (n % 4) + 1,
        n === 5 ? "needs_review" : "auto_validated",
        [4, 6].includes(n) ? "same" : null,
      );
      for (let i = 1; i <= 4; i++) {
        db.prepare("INSERT INTO options VALUES (?,?,?,?)").run(
          id,
          i,
          n === 3 && i === 1 ? null : "Choice " + i,
          n === 3 && i === 1 ? "assets/demo/a.png" : null,
        );
      }
    }
  })();
  db.exec(`INSERT INTO question_assets VALUES
    ('diagram','q3','question','assets/demo/q.png',1,2,NULL),
    ('option','q3','option','assets/demo/a.png',2,2,NULL),
    ('hidden','q6','question','assets/demo/h.png',1,2,NULL)`);
  fs.mkdirSync(path.join(assets, "demo"), { recursive: true });
  for (const name of ["q", "a", "h"])
    fs.writeFileSync(path.join(assets, "demo", name + ".png"), png);
}

async function setup(copyBank = false) {
  const reports = path.join(root, "data/reports");
  fs.mkdirSync(reports, { recursive: true });
  const dir = fs.mkdtempSync(path.join(reports, "phase5-"));
  const database = path.join(dir, "test.db");
  const assets = path.join(copyBank ? root : dir, "assets");
  process.env.SSC_HISTORY_DIRECTORY = path.join(dir, "history");
  const { listAttempts } = require("../server/utils/fileStore");
  if (listAttempts("mock").length || listAttempts("quiz").length)
    throw new Error("Expected empty scratch history before starting the test app.");
  if (copyBank) {
    const original = new Database(path.join(root, "database/ssc_pyq.db"), { readonly: true });
    try {
      await original.backup(database);
    } finally {
      original.close();
    }
  }
  const db = new Database(database);
  if (!copyBank) synthetic(db, assets);
  const app = require("../server/server").createApp({ database, assets });
  const server = app.listen(0, "127.0.0.1");
  await once(server, "listening");
  const api = "http://127.0.0.1:" + server.address().port + "/api";
  function close() {
    server.close();
    app.locals.close();
    db.close();
  }
  return { api, db, dir, close, root };
}

module.exports = { setup };
