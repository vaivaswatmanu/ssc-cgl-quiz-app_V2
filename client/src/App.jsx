import { useState } from "react";
import JsonPasteScreen from "./components/JsonPasteScreen";
import TestScreen from "./components/TestScreen";
import ResultDashboard from "./components/ResultDashboard";
import ReviewScreen from "./components/ReviewScreen";
import SavedAttempts from "./components/SavedAttempts";
import { calculateResult } from "./utils/scoring";
import { abandonPaper, saveAttemptToBackend, submitPaper } from "./utils/api";
import "./styles.css";

function App() {
  const [screen, setScreen] = useState("paste");
  const [testData, setTestData] = useState(null);
  const [submission, setSubmission] = useState(null);
  const [summary, setSummary] = useState(null);
  const [saveStatus, setSaveStatus] = useState("idle");
  const [savedFolderName, setSavedFolderName] = useState("");
  const [historyMode, setHistoryMode] = useState("quiz");
  const [submitError, setSubmitError] = useState("");

  function handleStartTest(data, fromBank = false) {
    setTestData(data);
    setSubmission(null);
    setSummary(null);
    setSaveStatus("idle");
    setSavedFolderName("");
    setScreen(fromBank ? "bankTest" : "test");
  }

  function handleBackToPaste() {
    if (screen === "bankTest") {
      if (!window.confirm("Leave this attempt? Your responses will be lost. The start stays recorded.")) return;
      abandonPaper(testData.bankAttemptId).catch(() =>
        console.warn("Attempt remains recorded as started."),
      );
    }
    setTestData(null);
    setSubmission(null);
    setSummary(null);
    setSaveStatus("idle");
    setSavedFolderName("");
    setScreen("paste");
  }
  function handleOpenHistory(mode) {
    setHistoryMode(mode);
    setScreen("history");
  }

  function handleOpenSavedAttempt({ testData, submission, summary, folderName }) {
    setTestData(testData);
    setSubmission(submission);
    setSummary(summary);
    setSaveStatus("saved");
    setSavedFolderName(folderName || "Loaded from history");
    setScreen("result");
  }

  async function handleSubmitTest(submissionData) {
    const finalSubmission = {
      testId: testData.testId,
      testName: testData.testName,
      subject: testData.subject || "general",
      mode: testData.mode,
      submittedAt: submissionData.submittedAt,
      totalTimeSeconds: submissionData.totalTimeSeconds,
      timerType: submissionData.timerType,
      timerMode: testData.timer?.mode || "test",
      autoSubmitted: submissionData.autoSubmitted,
      pauseCount: submissionData.pauseCount || 0,
      totalPausedSeconds: submissionData.totalPausedSeconds || 0,
      sectionTimings: submissionData.sectionTimings || {},
      responses: submissionData.responses,
    };

    const finalSummary = calculateResult(testData, submissionData.responses);

    setSubmission(finalSubmission);
    setSummary(finalSummary);
    setScreen("result");

    try {
      setSaveStatus("saving");

      const saveResponse = await saveAttemptToBackend({
        questions: testData,
        submission: finalSubmission,
        summary: finalSummary,
      });

      setSavedFolderName(saveResponse.data.folderName);
      setSaveStatus("saved");
    } catch (error) {
      console.error("Save failed:", error);
      setSaveStatus("failed");
    }
  }

  async function handlePaperSubmit(responses) {
    setSubmission(responses);
    setScreen("submitting");
    setSubmitError("");
    try {
      const saved = await submitPaper(testData, responses);
      handleOpenSavedAttempt({ ...saved, testData: saved.questions });
    } catch (err) {
      setSubmitError(err.message || "Could not save the attempt.");
    }
  }

  if (screen === "submitting") {
    return (
      <div className="page">
        <div className="card">
          <h1>{submitError ? "Submission pending" : "Scoring your answers…"}</h1>
          {submitError && (
            <>
              <p className="error-box" role="alert">
                {submitError}
              </p>
              <p>Your responses are still in this tab. Check the local server and try again.</p>
              <div className="button-row">
                <button className="primary" onClick={() => handlePaperSubmit(submission)}>
                  Retry submission
                </button>
                <button
                  onClick={() => {
                    if (window.confirm("Discard your unsaved responses?")) {
                      abandonPaper(testData.bankAttemptId).catch(() => {});
                      handleBackToPaste();
                    }
                  }}
                >
                  Discard
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    );
  }

  if (screen === "paste") {
    return (
      <JsonPasteScreen
        onStartTest={handleStartTest}
        onStartPaper={(data) => handleStartTest(data, true)}
        onOpenHistory={handleOpenHistory}
      />
    );
  }

  if ((screen === "test" || screen === "bankTest") && testData) {
    return (
      <TestScreen
        testData={testData}
        onBack={handleBackToPaste}
        onSubmitTest={screen === "bankTest" ? handlePaperSubmit : handleSubmitTest}
      />
    );
  }

  if (screen === "result" && testData && submission && summary) {
    return (
      <ResultDashboard
        testData={testData}
        submission={submission}
        summary={summary}
        saveStatus={saveStatus}
        savedFolderName={savedFolderName}
        onBackToHome={handleBackToPaste}
        onReviewAnswers={() => setScreen("review")}
      />
    );
  }
  if (screen === "review" && testData && submission && summary) {
    return (
      <ReviewScreen
        testData={testData}
        submission={submission}
        summary={summary}
        onBackToResult={() => setScreen("result")}
        onBackToHome={handleBackToPaste}
      />
    );
  }
  if (screen === "history") {
    return (
      <SavedAttempts
        mode={historyMode}
        onBackToHome={handleBackToPaste}
        onOpenAttempt={handleOpenSavedAttempt}
      />
    );
  }

  return null;
}

export default App;
