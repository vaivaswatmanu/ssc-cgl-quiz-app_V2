import { useEffect, useState } from "react";
import "../bank.css";
import { getOverview } from "../utils/api";
import { paperName } from "./paperName";
import PracticeSettings from "./PracticeSettings";
import CustomPractice from "./CustomPractice";
import OriginalMocks from "./OriginalMocks";
import ReservationManager from "./ReservationManager";

const tabs = ["Shift practice", "Custom practice", "Original mocks", "Manage bank"];

function ShiftPractice({ papers, onStart }) {
  const [id, setId] = useState("");
  const practice = papers.filter((p) => p.usage_type === "practice");
  const paper = practice.find((p) => p.id === id) || practice.find((p) => p.available) || practice[0];
  if (!paper) return <p className="empty-state">No practice shifts. Review imported shifts in Manage bank.</p>;
  return (
    <>
      <label className="bank-select">
        Exam shift
        <select value={paper.id} onChange={(e) => setId(e.target.value)}>
          {practice.map((p) => (
            <option value={p.id} key={p.id}>{paperName(p)} · {p.completeness_status}</option>
          ))}
        </select>
      </label>
      {paper.available ? <PracticeSettings key={paper.id} paper={paper} onStart={onStart} /> :
        <p className="empty-state">No eligible questions in this shift.</p>}
    </>
  );
}

export default function PaperPicker({ onStart, onOpenHistory }) {
  const [bank, setBank] = useState(null);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [tab, setTab] = useState(0);
  useEffect(() => {
    let active = true;
    getOverview().then((data) => {
      if (active) setBank(data);
    }).catch(() => {
      if (active) setFailed(true);
    });
    return () => { active = false; };
  }, [reload]);

  const totals = bank?.totals;
  return (
    <div className="bank-picker">
      <div className="bank-header">
        <h2>Previous year questions</h2>
        <div>
          <button onClick={() => onOpenHistory("mock")}>Mock History</button>
          <button onClick={() => onOpenHistory("quiz")}>Quiz History</button>
        </div>
      </div>
      {failed ? (
        <div className="error-box" role="alert">
          Could not open the bank. Check the server and run the database initializer.{" "}
          <button onClick={() => { setFailed(false); setReload((n) => n+1); }}>Retry</button>
        </div>
      ) : !bank ? <p>Loading papers…</p> : (
        <>
          <div className="bank-metrics">
            <div><strong>{totals.available}</strong>Ready for practice</div>
            <div><strong>{totals.questions}</strong>Imported questions</div>
            <div><strong>{bank.papers.filter((p) => p.usage_type === "reserved").length}</strong>Reserved shifts</div>
            <div><strong>{totals.review}</strong>Needs review</div>
          </div>
          <nav className="bank-tabs" aria-label="Question bank">
            {tabs.map((label, i) => (
              <button key={label} aria-pressed={tab === i} onClick={() => setTab(i)}>{label}</button>
            ))}
          </nav>
          {tab === 0 && <ShiftPractice papers={bank.papers} onStart={onStart} />}
          {tab === 1 && <CustomPractice totals={totals} onStart={onStart} />}
          {tab === 2 && <OriginalMocks papers={bank.papers} onStart={onStart} />}
          {tab === 3 && <ReservationManager bank={bank} onSave={setBank} />}
        </>
      )}
    </div>
  );
}
