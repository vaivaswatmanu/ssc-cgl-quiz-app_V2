import { useEffect, useState } from "react";
import { getAnalytics } from "../utils/api";
import PracticeSettings from "./PracticeSettings";
import CustomPractice from "./CustomPractice";
import "../analytics.css";

const percent = n => n == null ? "—" : n + "%";
const seconds = n => n == null ? "—" : n + "s";
const date = ms => new Date(ms).toLocaleString("en-IN", {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
});
const strategies = {
  due: ["Due now", "Repeated mistakes come first, then other misses, scheduled reviews and skipped questions."],
  wrong: ["Mistakes", "Try questions you got wrong on the latest submission."],
  repeat: ["Repeated mistakes", "Your last answer was wrong and you’ve missed the question at least twice."],
  skipped: ["Skipped", "Return to questions left unanswered on your latest submission."],
  slow: ["Slow correct", "Your last answer was correct but took over 1.5 times the estimated solving time."],
  weak: ["Weak topics", "Try new questions from topics or subtopics with less than 70% accuracy across at least three distinct answered questions."],
  fresh: ["Never started", "Explore questions that have never been included in a bank start."],
};

function Metric({ name, value, note }) {
  return <div><span>{name}</span><strong>{value}</strong><small>{note}</small></div>;
}

function Breakdown({ rows, topics, onPick }) {
  return <div className="progress-list">
    <div className="progress-row progress-label"><span>Area</span><span>Accuracy</span><span>Right / tried</span><span>Skipped</span><span>Avg time</span></div>
    {rows.map(r => <div key={r.id || r.name} className="progress-row">
      <div>{onPick ? <button className="area-link" onClick={() => onPick(r)}>{r.name}</button> : <b>{r.name}</b>}
        {r.weak && <small className="weak-flag">Needs practice · {percent(r.latestAccuracy)} latest</small>}
        {topics && <small>{r.subject}{r.parent_id && " / " + topics.find(t => t.id === r.parent_id)?.name}</small>}
      </div>
      <div className="accuracy-bar"><span><i style={{width: percent(r.accuracy ?? 0)}} /></span>{percent(r.accuracy)}</div>
      <span><small>Right / tried </small>{r.correct} / {r.answered}</span>
      <span><small>Skipped </small>{r.skipped}</span>
      <span><small>Avg </small>{seconds(r.average)}</span>
    </div>)}
  </div>;
}

function Performance({ data, revise, onStart }) {
  const [group, setGroup] = useState("Subjects");
  const [picked, setPicked] = useState(null);
  const [query, setQuery] = useState("");
  const { total, counts, topics } = data;
  const focus = counts.due ? "due" : counts.weak ? "weak" : "fresh";
  const topicMode = group === "Topics" || group === "Subtopics";
  const rows = topicMode ? topics.filter(t => Boolean(t.parent_id) === (group === "Subtopics") &&
    (t.name + " " + t.subject).toLowerCase().includes(query.toLowerCase())) :
    group === "Difficulty" ? data.levels : data.sections;
  const sorted = [...rows].sort((a,b) => Number(b.weak) - Number(a.weak) ||
    (a.accuracy ?? 101) - (b.accuracy ?? 101) || b.skipped - a.skipped || a.name.localeCompare(b.name));
  return <>
    <div className="insight-metrics">
      <Metric name="Accuracy" value={percent(total.accuracy)} note={total.correct + " correct of " + total.answered + " answered"} />
      <Metric name="Average time" value={seconds(total.average)} note="Per timed answer" />
      <Metric name="Weighted accuracy" value={percent(total.adjusted)} note="Adjusted for difficulty" />
      <Metric name="Bank coverage" value={percent(pctOf(data.exposed, data.available))}
        note={data.exposed + " of " + data.available + " questions seen"} />
    </div>
    <div className="next-session">
      <div>
        <b>{counts.due ? data.log.filter(q => q.flags.includes("due")).length + " questions due for revision" :
          counts.weak ? "Practise your weaker topics" : "Build your coverage"}</b>
        {data.loaded > 0 && <p>{data.loaded} {data.loaded === 1 ? "submission" : "submissions"} · {total.wrong} wrong · {total.skipped} skipped · {total.slow} slow correct</p>}
        {!total.answered && <p>Submit answers to see your accuracy. Skips don’t lower it.</p>}
      </div>
      <button className="primary" onClick={() => revise(focus)}>Plan practice →</button>
    </div>
    <div className="insight-heading"><h3>Performance breakdown</h3>
      <select aria-label="Breakdown" value={group} onChange={e => { setGroup(e.target.value); setPicked(null); setQuery(""); }}>
        {["Subjects","Topics","Subtopics","Difficulty"].map(g => <option key={g}>{g}</option>)}
      </select>
    </div>
    {topicMode && <div className="insight-heading">
      <p>Select a topic to build a practice set.</p>
      <input type="search" aria-label="Search topics" placeholder="Search topics" value={query} onChange={e => setQuery(e.target.value)} />
    </div>}
    {picked && <div className="topic-builder">
      <div className="insight-heading"><h3>Topic practice</h3><button onClick={() => setPicked(null)}>Close</button></div>
      <CustomPractice key={picked.id} initialTopic={picked} topics={topics} onStart={onStart} />
    </div>}
    {sorted.length ? <Breakdown rows={sorted} topics={topicMode ? topics : null} onPick={topicMode ? row => {
      setPicked(row);
      requestAnimationFrame(() => document.querySelector(".topic-builder")?.scrollIntoView({block: "start"}));
    } : null} /> : <p className="bank-note">{query ? "No matching topics." : "No submitted results in this view yet."}</p>}
    <details className="insight-help"><summary>How the numbers work</summary>
      <p>Accuracy divides correct answers by all answers. Weighted accuracy gives easy and unrated answers weight 1, moderate 1.5 and hard 2. Time excludes skips. Difficulty and time targets are estimates.</p>
      <p>Each submission counts in the table. Weak areas use the latest scored answer for each distinct question, with at least three answered and accuracy below 70%. Coverage counts unique questions included in a start, even if you left early.</p>
      <p>Question statistics use currently eligible PYQs with matching saved bank records. Imported JSON scores appear separately in Compare mocks.</p>
    </details>
  </>;
}

function pctOf(a,b) {
  return b ? Math.round(1000 * a / b) / 10 : null;
}

function Revision({ data, strategy, choose, onStart }) {
  const [requested, setRequested] = useState(null);
  const [filter, setFilter] = useState("all");
  const [limit, setLimit] = useState(12);
  const sizes = data.sizes[strategy];
  const count = sizes.includes(requested) ? requested : sizes.find(n => n >= 10) ?? sizes.at(-1);
  const filtered = data.log.filter(q => filter === "all" || (filter === "later" ? q.due > data.now : q.flags.includes(filter)));
  return <>
    <h3>Personalised practice</h3>
    <div className="revision-choices">
      {Object.entries(strategies).map(([id, [name]]) =>
        <button key={id} aria-pressed={strategy === id} onClick={() => choose(id)}>
          {name}<b>{data.counts[id]}</b>
        </button>)}
    </div>
    <p className="bank-note">{strategies[strategy][1]} Counts include complete passage groups.</p>
    {count ? <div className="revision-settings">
      <label>Questions in this set <select value={count} onChange={e => setRequested(Number(e.target.value))}>
        {sizes.map(n => <option key={n}>{n}</option>)}
      </select></label>
      <PracticeSettings onStart={onStart} custom={{ revision: { strategy, subject: data.subject }, count }} />
    </div> : <p className="empty-state">No sets available here. Choose another group or subject.</p>}
    <details className="insight-help"><summary>How spaced revision works</summary>
      <p>Wrong or skipped questions are due immediately. A slow correct answer is due in 24 hours. Each on-time correct review schedules another after 1, 3, 7, 14 and then 30 days. Early repeats don’t advance the schedule. Refresh for new due dates.</p>
    </details>
    <div className="insight-heading"><h3>Question history · {filtered.length}</h3>
      <select aria-label="History filter" value={filter} onChange={e => { setFilter(e.target.value); setLimit(12); }}>
        <option value="all">All revision history</option>
        {["due","wrong","repeat","skipped","slow"].map(k => <option key={k} value={k}>{strategies[k][0]}</option>)}
        <option value="later">Due later</option>
      </select>
    </div>
    {filtered.slice(0, limit).map(q => <details key={q.paper + "/" + q.number} className="revision-entry">
      <summary>
        <b>{q.label} · Q{q.number}</b>
        <span>{q.date ? [q.date, q.shift].filter(Boolean).join(" · ") : q.paper}</span>
        <span>{q.misses} wrong · {q.due <= data.now ? "Due now" : date(q.due)}</span>
      </summary>
      <p>{q.subject} · {q.events.length} submissions · Target {seconds(q.target)}</p>
      {q.events.map((e,i) => <div key={i}>{date(e.at)} · {e.result}{e.slow ? " (slow)" : ""} · {seconds(e.seconds)}</div>)}
    </details>)}
    {!filtered.length && <p className="bank-note">No questions match this history filter.</p>}
    {filtered.length > limit && <button onClick={() => setLimit(limit + 25)}>Show more</button>}
  </>;
}

function Compare({ mocks, onOpenHistory }) {
  const [first, setFirst] = useState(0);
  const [second, setSecond] = useState(mocks.length > 1 ? 1 : 0);
  const a = mocks[first], b = mocks[second];
  function picker(label, value, change) {
    return <label>{label}<select value={value} onChange={e => change(Number(e.target.value))}>
      {mocks.map((m,i) => <option key={i} value={i}>{date(m.at)} · {m.name} ({m.source})</option>)}
    </select></label>;
  }
  const measures = [
    ["Score", m => m.score + " / " + m.maxScore], ["Score %", m => percent(m.percent)],
    ["Accuracy", m => percent(m.accuracy)], ["Correct", m => m.correct], ["Wrong", m => m.wrong],
    ["Skipped", m => m.skipped], ["Total time", m => seconds(m.seconds)],
  ];
  return <>
    <div className="insight-heading"><h3>Compare mocks · {mocks.length}</h3><button onClick={() => onOpenHistory("mock")}>Mock History</button></div>
    <p className="bank-note">Includes saved JSON and bank mocks. Check the totals and marking scheme when comparing different papers.</p>
    {mocks.length < 2 ? <p>Submit two mocks to compare your results.</p> : <>
      <div className="compare-pickers">{picker("Mock A",first,setFirst)}{picker("Mock B",second,setSecond)}</div>
      {first === second ? <p>Choose two different submissions.</p> :
        <table className="compare-table"><thead><tr><th>Measure</th><th>Mock A</th><th>Mock B</th></tr></thead>
          <tbody>{measures.map(([name, value]) =>
            <tr key={name}><th>{name}</th><td>{value(a)}</td><td>{value(b)}</td></tr>)}</tbody>
        </table>}
    </>}
  </>;
}

export default function Analytics({ onStart, onOpenHistory }) {
  const [subject, setSubject] = useState("");
  const [page, setPage] = useState("Performance");
  const [strategy, setStrategy] = useState("due");
  const [data, setData] = useState(null);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let live = true;
    getAnalytics(subject).then(result => { if (live) setData(result); })
      .catch(err => { if (live) setData({ error: err.message }); });
    return () => { live = false; };
  }, [subject,refresh]);
  function reload(next) {
    setData(null);
    setSubject(next);
    setRefresh(v => v+1);
  }
  if (!data) return <p role="status">Reading saved attempts…</p>;
  if (data.error) return <p role="alert">{data.error} <button onClick={() => reload("")}>Reload</button></p>;
  return <section className="bank-picker insights">
    <div className="insight-heading">
      <h2>Your progress</h2>
      {page !== "Compare mocks" && <select aria-label="Analytics subject" value={subject} onChange={e => reload(e.target.value)}>
        <option value="">All subjects</option>
        {data.subjects.map(s => <option key={s}>{s}</option>)}
      </select>}
      <button onClick={() => reload(subject)}>Refresh</button>
    </div>
    <nav aria-label="Analytics views" className="insight-nav">
      {["Performance","Revision","Compare mocks"].map(k => <button key={k} aria-pressed={k===page} onClick={() => setPage(k)}>{k}</button>)}
    </nav>
    {data.missing > 0 && <p role="status">{data.missing} saved results unavailable or incomplete. Start history is retained.</p>}
    {page === "Performance" && <Performance data={data} onStart={onStart}
      revise={s => { setStrategy(s); setPage("Revision"); }} />}
    {page === "Revision" && <Revision data={data} strategy={strategy} choose={setStrategy} onStart={onStart} />}
    {page === "Compare mocks" && <Compare mocks={data.mocks} onOpenHistory={onOpenHistory} />}
  </section>;
}
