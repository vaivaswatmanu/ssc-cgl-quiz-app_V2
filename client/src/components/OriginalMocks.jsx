import { useState } from "react";
import { startOriginal } from "../utils/api";
import { paperName } from "./paperName";

function value(p, key) {
  if (key === "exposure") return p.starts || p.custom_starts ? "Started" : "Unattempted";
  if (key === "shift_label") return p.shift_label || (p.shift && "Shift " + p.shift) || "Unknown";
  return String(p[key] ?? "Unknown");
}

export default function OriginalMocks({ papers, onStart }) {
  const [filters, setFilters] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const assigned = papers.filter((p) => p.usage_type !== "unassigned");
  const matching = assigned.filter((p) => Object.entries(filters).every(([k, v]) => !v || value(p, k) === v));
  async function start(p) {
    if (!window.confirm("Start " + paperName(p) + "? This records exposure immediately, even if you leave.")) return;
    setBusy(true);
    setError("");
    try {
      onStart(await startOriginal(p.id));
    } catch (err) {
      setBusy(false);
      setError(err.message);
    }
  }
  return (
    <>
      <div className="bank-heading">
        <p>Original mocks use the verified paper’s order, duration and marks. Reserved shifts stay reserved after use.</p>
        <button onClick={() => setFilters({})}>Reset filters</button>
      </div>
      <div className="bank-fields">
        {Object.entries({ exam: "Exam", exam_year: "Exam cycle", tier: "Tier", exam_date: "Date",
          shift_label: "Shift", usage_type: "Allocation", exposure: "Attempt status" }).map(([key, label]) =>
          <label key={key}>{label}
            <select value={filters[key] || ""} onChange={(e) => setFilters({ ...filters, [key]: e.target.value })}>
              <option value="">Any</option>
              {[...new Set(assigned.map((p) => value(p, key)))].map((v) => <option key={v}>{v}</option>)}
            </select>
          </label>)}
      </div>
      {error && <p role="alert" className="error-box">{error}</p>}
      {!matching.length && <p className="empty-state">No assigned shifts match these filters.</p>}
      {matching.map((p) => (
        <div className="paper-row" key={p.id}>
          <div>
            <span className={"allocation " + p.usage_type}>{p.usage_type}</span>
            <strong>{paperName(p)}</strong>
            <p>{p.completeness_status} · {p.imported} imported · {value(p, "exposure")} · {p.original_starts} original starts</p>
            {p.original_ready ? <p>{p.duration_minutes} min · +{p.positive_marks} correct · −{p.negative_marks} wrong</p> :
              <p>Requires a complete, verified paper with cleared questions, duration and marks.</p>}
          </div>
          <button className="primary" disabled={busy || !p.original_ready} onClick={() => start(p)}>
            {p.original_ready ? "Start original mock" : "Unavailable"}
          </button>
        </div>
      ))}
    </>
  );
}
