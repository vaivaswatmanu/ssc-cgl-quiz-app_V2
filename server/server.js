const path = require("node:path");
const express = require("express");
const cors = require("cors");
const attemptsRoutes = require("./routes/attempts");
const papers = require("./routes/papers");

function createApp({
  database = path.join(__dirname, "../database/ssc_pyq.db"),
  assets = path.join(__dirname, "../assets"),
} = {}) {
  const app = express();
  const bank = papers({ database, assets });
  app.use(cors({ origin: /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/ }));
  app.use(express.json({ limit: "10mb" }));
  app.get("/", (req, res) => res.send("SSC Quiz App Backend Running"));
  app.use("/api/attempts", attemptsRoutes);
  app.use("/api/papers", bank);
  app.locals.close = bank.close;
  return app;
}

if (require.main === module) {
  createApp().listen(5000, "localhost", () =>
    console.log("Server running on http://localhost:5000"),
  );
}

module.exports = { createApp };
