import { useState } from "react";
import { startCustom, startPaper } from "../utils/api";

export default function PracticeSettings({ paper = {}, onStart, custom, disabled }) {
  const [timer, setTimer] = useState("practice");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const omitted = paper.total_questions - paper.available;
  const sectional = timer === "sectional";

  async function begin(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const config = {
        positive: Number(form.get("positive")),
        penalty: Number(form.get("penalty")),
        timer: {
          type: sectional ? "strict" : timer,
          mode: sectional ? "sectional" : "test",
          durationMinutes: Number(form.get("minutes") || paper.duration_minutes || 60),
        },
      };
      onStart(custom ? await startCustom({ ...config, ...custom }) : await startPaper(paper.id, config));
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  }

  return (
    <form onSubmit={begin}>
      {!custom && <div className="bank-summary">
        <div>
          <strong>
            {paper.available}{paper.total_questions ? " of " + paper.total_questions : ""} questions available
          </strong>
          <p>
            {omitted > 0
              ? `${omitted} excluded from practice. Original question numbers are shown.`
              : "Questions follow the source order."}
          </p>
        </div>
        <span>
          {paper.starts
            ? `Started ${paper.starts} time${paper.starts === 1 ? "" : "s"}`
            : "Not started"}
        </span>
      </div>}
      <div className="timer-config-box bank-settings">
        <label>
          Timer
          <select value={timer} onChange={(e) => setTimer(e.target.value)}>
            <option value="practice">Count up</option>
            <option value="strict">Full countdown</option>
            {!custom && <option value="sectional">Section countdown</option>}
            <option value="none">No timer</option>
          </select>
        </label>
        {(timer === "strict" || sectional) && (
          <label>
            {sectional ? "Minutes per section" : "Minutes"}
            <input
              key={timer}
              name="minutes"
              type="number"
              required
              min="0.1"
              max="1440"
              step="0.1"
              defaultValue={sectional ? 15 : (paper.duration_minutes ?? 60)}
            />
          </label>
        )}
        <label>
          Marks per correct
          <input
            type="number"
            required
            name="positive"
            min="0.01"
            step="0.01"
            defaultValue={paper.positive_marks ?? 2}
          />
        </label>
        <label>
          Penalty per wrong
          <input
            type="number"
            required
            name="penalty"
            min="0"
            step="0.01"
            defaultValue={paper.negative_marks ?? 0.5}
          />
        </label>
      </div>
      <p className="muted">
        {custom ? "Selected questions count as seen as soon as you start." :
          "These settings apply to this attempt only. Leaving early still counts as a start."}
      </p>
      {error && (
        <p role="alert" className="error-box">
          {error}
        </p>
      )}
      <button className="primary" disabled={busy || disabled || (!custom && !paper.available)}>
        {busy ? "Starting…" : custom?.revision ? "Start personalised practice" : custom ? "Start custom practice" : "Start practice"}
      </button>
    </form>
  );
}
