import { useState } from "react";
import { saveAllocations } from "../utils/api";
import { paperName } from "./paperName";

function cycleOf(paper) {
  if (!paper.exam_year) return null;
  return paper.exam_year <= 2024 ? "2024 and earlier" : String(paper.exam_year);
}

export default function ReservationManager({ bank, onSave }) {
  const { papers, targets, totals } = bank;
  const [draft, setDraft] = useState({});
  const [suggestions, setSuggestions] = useState({});
  const [rates, setRates] = useState({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");
  const usage = (p) => draft[p.id] ?? suggestions[p.id] ?? p.usage_type;
  const percent = (t) => rates[t.cycle] ?? t.practice_percent;
  const changes = papers.filter((p) => usage(p) !== p.usage_type)
    .map((p) => ({ id: p.id, from: p.usage_type, to: usage(p) }));
  const targetChanges = targets.filter((t) => Number(percent(t)) !== t.practice_percent)
    .map((t) => ({ cycle: t.cycle, from: t.practice_percent, to: Number(percent(t)) }));
  const valid = targets.every((t) => percent(t) !== "" && Number.isInteger(Number(percent(t))) &&
    percent(t) >= 0 && percent(t) <= 100);
  const count = changes.length + targetChanges.length;

  function reset() {
    setDraft({});
    setSuggestions({});
    setRates({});
    setError("");
    setMessage("");
  }

  function suggest() {
    const next = {};
    for (const t of targets) {
      const group = papers.filter((p) => cycleOf(p) === t.cycle);
      let needed = Math.round(group.length * percent(t) / 100) -
        group.filter((p) => (draft[p.id] ?? p.usage_type) === "practice").length;
      for (const p of group) {
        if (p.usage_type !== "unassigned" || Object.hasOwn(draft, p.id) || p.starts || p.custom_starts)
          continue;
        next[p.id] = needed > 0 ? "practice" : "reserved";
        needed--;
      }
    }
    setSuggestions(next);
    setFilter("");
    setMessage("Draft only. Assigned shifts, prior starts, manual choices and unknown cycles are unchanged.");
  }

  async function save() {
    const lines = [
      ...changes.map((c) => c.id + " · " + c.from + " → " + c.to),
      ...targetChanges.map((t) => t.cycle + " · " + t.from + "% → " + t.to + "% practice"),
    ];
    if (!window.confirm(["Apply these changes to the local bank?", ...lines,
      "Finish any active attempts first. Changes can affect open tests and linked duplicates."].join("\n"))) return;
    setBusy(true);
    try {
      const data = await saveAllocations(changes, targetChanges);
      onSave(data);
      reset();
      setMessage("Saved. The practice counts are up to date.");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  const visible = papers.filter((p) => !filter || p.usage_type === filter);
  const unassigned = papers.filter((p) => p.usage_type === "unassigned").length;
  return (
    <div className="bank-manager">
      <p className="bank-note">
        {papers.length} shifts · {unassigned} unassigned · {totals.submissions} submitted attempts · {totals.open} open starts · {totals.custom} custom starts
      </p>
      <h3>Allocation targets</h3>
      <p className="bank-note">Set the practice share for each exam cycle. The rest is reserved.
        Suggestions only fill untouched, unassigned shifts. Assign unknown cycles manually.</p>
      <div className="bank-fields targets">
        {targets.map((t) => {
          const n = papers.filter((p) => cycleOf(p) === t.cycle).length;
          const target = Math.round(n * percent(t) / 100);
          return (
            <label key={t.cycle}>{t.cycle} · practice %
              <input type="number" required min="0" max="100" step="1" value={percent(t)}
                onChange={(e) => { setMessage(""); setSuggestions({}); setRates({ ...rates, [t.cycle]: e.target.value }); }} />
              <span>{valid ? target + " practice · " + (n-target) + " reserved" : "Enter 0 to 100"}</span>
            </label>
          );
        })}
      </div>
      <button disabled={busy || !valid || !unassigned} onClick={suggest}>Suggest allocations</button>
      <div className="bank-heading">
        <h3>Whole shifts</h3>
        <select aria-label="Filter by saved allocation" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="">All allocations</option>
          <option value="unassigned">Unassigned</option>
          <option value="reserved">Reserved</option>
          <option value="practice">Practice</option>
        </select>
      </div>
      {visible.map((p) => (
        <div className="paper-row" key={p.id}>
          <div>
            <strong>{paperName(p)}</strong>
            {(!p.exam_date || (!p.shift_label && !p.shift)) && <p>{p.id}</p>}
            <p>Cycle {p.exam_year || "unknown"} · {p.completeness_status} · {p.starts} shift starts · {p.custom_starts} custom starts</p>
            <p>Saved as {p.usage_type}{usage(p) !== p.usage_type ? " · unsaved change" : ""}</p>
          </div>
          <select aria-label={"Allocation for " + paperName(p)} value={usage(p)} disabled={busy}
            onChange={(e) => { setMessage(""); setDraft({ ...draft, [p.id]: e.target.value }); }}>
            <option value="unassigned">Unassigned</option>
            <option value="reserved">Reserved</option>
            <option value="practice">Practice</option>
          </select>
        </div>
      ))}
      {!visible.length && <p className="empty-state">No matching shifts.</p>}
      <p className="bank-note">Reserving a shift also hides known duplicates from practice. Changing a status keeps all past starts.</p>
      {error && <p className="error-box" role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      <div className="button-row">
        <button className="primary" disabled={busy || !count || !valid} onClick={save}>
          {busy ? "Saving…" : "Review changes (" + count + ")"}
        </button>
        <button onClick={reset} disabled={busy}>Discard draft</button>
      </div>
    </div>
  );
}
