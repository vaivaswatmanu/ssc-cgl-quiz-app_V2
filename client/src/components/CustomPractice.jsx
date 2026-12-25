import { useEffect, useState } from "react";
import { getPracticeOptions } from "../utils/api";
import PracticeSettings from "./PracticeSettings";

function descendants(root, topics) {
  const paths = [];
  function visit(parent, path, seen) {
    for (const child of topics) {
      if (child.parent_id !== parent || seen.includes(child.id)) continue;
      const name = [...path, child.name];
      paths.push({ id: child.id, name: name.join(" / ") });
      visit(child.id, name, [...seen, child.id]);
    }
  }
  if (root) visit(root, [], [root]);
  return paths;
}

export default function CustomPractice({ totals = {}, onStart, initialTopic, topics: initialTree }) {
  const [filters, setFilters] = useState(initialTopic ? { subject: initialTopic.subject, topic: initialTopic.id } : {});
  const [root, setRoot] = useState(() => {
    let node = initialTopic;
    const seen = new Set();
    while (node?.parent_id && !seen.has(node.id)) {
      seen.add(node.id);
      node = initialTree.find(t => t.id === node.parent_id);
    }
    return node?.id || "";
  });
  const [preview, setPreview] = useState(null);
  const [requested, setRequested] = useState(null);
  useEffect(() => {
    let active = true;
    getPracticeOptions(filters).then((data) => {
      if (active) setPreview({ filters, ...data });
    }).catch((err) => {
      if (active) setPreview((p) => ({ ...p, filters, error: err.message }));
    });
    return () => { active = false; };
  }, [filters]);

  const pending = preview?.filters !== filters;
  const { years = [], exams = [], subjects = [], topics = [], counts = [], available = 0 } = preview || {};
  const count = requested ?? counts.find((n) => n >= 10) ?? counts.at(-1) ?? "";
  const valid = counts.includes(Number(count));
  const current = topics.filter((t) => !filters.subject || t.subject === filters.subject);
  const subtopics = descendants(root, current);
  function change(field, value) {
    const next = { ...filters, [field]: value };
    if (field === "subject") {
      next.topic = "";
      setRoot("");
    }
    if (field === "yearField") {
      next.from = "";
      next.to = "";
    }
    setFilters(next);
  }
  function select(field, label, choices, empty = "Any") {
    return (
      <label>{label}
        <select value={filters[field] || ""} onChange={(e) => change(field, e.target.value)}>
          <option value="">{empty}</option>
          {choices.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </label>
    );
  }
  const nearest = counts.find((n) => n >= Number(count)) ?? counts.at(-1);
  const estimates = [
    totals.aiRated > 0 && `${totals.aiRated} AI`,
    totals.ruleRated > 0 && `${totals.ruleRated} rule-based`,
  ].filter(Boolean);
  const estimateCount = (totals.aiRated || 0) + (totals.ruleRated || 0);
  return (
    <div className="custom-practice">
      <div className="bank-heading">
        <p>Draw a random set from eligible practice shifts. Shared passages stay together.</p>
        <button onClick={() => { setFilters({}); setRoot(""); setRequested(null); }}>Reset filters</button>
      </div>
      <div className="bank-fields">
        {select("exam", "Exam", exams, "All exams")}
        <label>Year basis
          <select value={filters.yearField || "cycle"} onChange={(e) => change("yearField", e.target.value)}>
            <option value="cycle">Exam cycle</option><option value="date">Sitting year</option>
          </select>
        </label>
        {select("from", "From year", years.filter((y) => !filters.to || y <= filters.to))}
        {select("to", "To year", years.filter((y) => !filters.from || y >= filters.from))}
        {select("subject", "Subject", subjects, "All subjects")}
        <label>Topic
          <select disabled={!current.length} value={root} onChange={(e) => {
            setRoot(e.target.value);
            change("topic", e.target.value);
          }}>
            <option value="">{current.length ? "All topics" : "No tagged topics"}</option>
            {current.filter((t) => !t.parent_id).map((t) =>
              <option key={t.id} value={t.id}>{!filters.subject ? t.subject + " · " : ""}{t.name}</option>)}
          </select>
        </label>
        <label>Subtopic
          <select disabled={!subtopics.length} value={filters.topic === root ? "" : filters.topic || ""}
            onChange={(e) => change("topic", e.target.value || root)}>
            <option value="">All subtopics</option>
            {subtopics.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </label>
        {select("difficulty", "Difficulty", ["easy", "moderate", "hard", "unrated"], "All levels")}
        <label>Attempt status
          <select value={filters.exposure || ""} onChange={(e) => change("exposure", e.target.value)}>
            <option value="">Any start history</option><option value="unseen">Never started</option>
            <option value="seen">Started before</option>
          </select>
        </label>
        <label>Question count
          <input type="number" min="1" max={available || 1} value={count}
            onChange={(e) => setRequested(e.target.value)} />
        </label>
        <div className="availability" role="status">
          <strong>{pending ? "Checking…" : available + " eligible questions"}</strong>
          {!pending && !valid && nearest ? (
            <button onClick={() => setRequested(nearest)}>Use {nearest} questions</button>
          ) : <span>{available ? "Counts include complete passage groups." : "Try broader filters."}</span>}
        </div>
      </div>
      {preview?.error && <p role="alert" className="error-box">{preview.error}</p>}
      <p className="bank-note">{!years.length && !pending && filters.yearField !== "date" &&
        "Exam cycles are unknown. Choose Sitting year to filter by date. "}
        {!initialTopic && <>{totals.tagged} tagged · {totals.rated} difficulty ratings
        {estimateCount > 0 && ` (${estimates.join(", ")} ${estimateCount === 1 ? "estimate" : "estimates"})`} · </>}
        Earlier shift starts count as seen.
      </p>
      <PracticeSettings custom={{ filters, count: Number(count) }}
        disabled={pending || !valid || !!preview?.error} onStart={onStart} />
    </div>
  );
}
