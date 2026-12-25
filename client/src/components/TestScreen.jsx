import { useEffect, useReducer, useRef } from "react";
import QuestionView from "./QuestionView";
import QuestionPalette from "./QuestionPalette";
import Timer from "./Timer";
import { initialSession, sessionReducer } from "../utils/testSession";

function timedAction(type, payload) {
  return { type, now: Date.now(), ...payload };
}

function TestScreen({ testData, onBack, onSubmitTest }) {
  const [state, dispatch] = useReducer(sessionReducer, testData, initialSession);
  const submitted = useRef(false);
  const {
    section: currentSectionIndex,
    index: currentQuestionIndex,
    responses,
    sectional: isSectionalMock,
  } = state;
  const isPaused = state.pausedAt !== null;
  const currentSection = testData.sections[currentSectionIndex];
  const currentQuestion = currentSection.questions[currentQuestionIndex];
  const currentResponse = responses[currentQuestion.questionId];
  const totalQuestions = testData.sections.reduce((sum, s) => sum + s.questions.length, 0);
  const globalQuestionNumber = testData.sections
    .slice(0, currentSectionIndex)
    .reduce((sum, s) => sum + s.questions.length, currentQuestionIndex + 1);

  useEffect(() => {
    const timer = setInterval(() => dispatch({ type: "tick", now: Date.now() }), 250);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (state.submission && !submitted.current) {
      submitted.current = true;
      onSubmitTest(state.submission);
    }
  }, [state.submission, onSubmitTest]);

  function send(type, payload = {}) {
    dispatch(timedAction(type, payload));
  }

  function moveToQuestion(section, index) {
    send("move", { section, index });
  }

  function goToNextQuestion() {
    const isLastQuestionInSection = currentQuestionIndex === currentSection.questions.length - 1;
    const isLastSection = currentSectionIndex === testData.sections.length - 1;

    if (!isLastQuestionInSection) {
      moveToQuestion(currentSectionIndex, currentQuestionIndex + 1);
      return;
    }
    if (isSectionalMock) {
      alert("You have reached the end of this section. Click Submit Section to move ahead.");
      return;
    }

    if (!isLastSection) {
      moveToQuestion(currentSectionIndex + 1, 0);
    }
  }

  function goToPreviousQuestion() {
    const isFirstQuestionInSection = currentQuestionIndex === 0;
    const isFirstSection = currentSectionIndex === 0;

    if (!isFirstQuestionInSection) {
      moveToQuestion(currentSectionIndex, currentQuestionIndex - 1);
      return;
    }

    if (!isFirstSection) {
      const previousSectionIndex = currentSectionIndex - 1;
      const previousSection = testData.sections[previousSectionIndex];

      moveToQuestion(previousSectionIndex, previousSection.questions.length - 1);
    }
  }

  return (
    <div className="test-page">
      <header className="test-header">
        <div>
          <h1>{testData.testName}</h1>
          <p>{testData.exam}</p>
        </div>

        <div className="test-header-right">
          <Timer
            timerType={testData.timer.type}
            elapsedSeconds={isSectionalMock ? state.elapsed - state.sectionStart : state.elapsed}
            remainingSeconds={(state.limit ?? 0) - (state.elapsed - state.sectionStart)}
            isPaused={isPaused}
          />

          {isPaused ? (
            <button className="primary" onClick={() => send("resume")}>
              Resume
            </button>
          ) : (
            <button onClick={() => send("pause")}>Pause</button>
          )}

          {isSectionalMock ? (
            <button
              className="danger"
              onClick={() => {
                const isLastSection = currentSectionIndex === testData.sections.length - 1;

                const confirmMessage = isLastSection
                  ? "Submit final section and finish the mock?"
                  : "Submit this section and move to next section? You cannot return later.";

                if (window.confirm(confirmMessage)) {
                  send("finish");
                }
              }}
              disabled={isPaused}
            >
              {currentSectionIndex === testData.sections.length - 1
                ? "Submit Final Section"
                : "Submit Section"}
            </button>
          ) : (
            <button
              className="danger"
              onClick={() => {
                if (window.confirm("Are you sure you want to submit the test?")) send("finish");
              }}
              disabled={isPaused}
            >
              Submit Test
            </button>
          )}
        </div>
      </header>

      <div className="section-tabs">
        {testData.sections.map((section, index) => {
          const isLocked = isSectionalMock && index !== currentSectionIndex;
          const tabStatus =
            index === currentSectionIndex
              ? "active"
              : isLocked
                ? index < currentSectionIndex
                  ? "completed locked"
                  : "locked"
                : "";

          return (
            <button
              key={section.sectionId}
              className={tabStatus}
              onClick={() => moveToQuestion(index, 0)}
              disabled={isPaused || isLocked}
              title={
                isSectionalMock && isLocked ? "This section is locked in sectional timer mode." : ""
              }
            >
              <span>{section.sectionName}</span>

              {isSectionalMock && index === currentSectionIndex && <small>Active</small>}

              {isSectionalMock && index !== currentSectionIndex && (
                <small>{index < currentSectionIndex ? "Completed" : "Locked"}</small>
              )}
            </button>
          );
        })}
      </div>
      {isSectionalMock && (
        <div className="sectional-notice">
          Sectional mode active: work only in the current section. Submit the section to move ahead.
          Completed sections are locked permanently.
        </div>
      )}
      <main className="test-layout">
        <section className="question-area">
          <QuestionView
            question={currentQuestion}
            questionNumber={globalQuestionNumber}
            totalQuestions={totalQuestions}
            selectedOptionId={currentResponse?.selectedOptionId}
            onSelectOption={(value) => send("select", { value })}
            disabled={isPaused}
          />

          <div className="question-tracking-row">
            <span>Visits: {currentResponse?.visitCount || 0}</span>
            <span>Time spent: {currentResponse?.timeSpentSeconds || 0}s</span>
          </div>

          <div className="action-bar">
            <button
              onClick={goToPreviousQuestion}
              disabled={
                isPaused ||
                (currentQuestionIndex === 0 && (isSectionalMock || currentSectionIndex === 0))
              }
            >
              Previous
            </button>

            <button onClick={() => send("select", { value: null })} disabled={isPaused}>
              Clear Response
            </button>

            <button
              className={currentResponse?.markedForReview ? "warning" : ""}
              onClick={() => send("mark")}
              disabled={isPaused}
            >
              {currentResponse?.markedForReview ? "Unmark Review" : "Mark for Review"}
            </button>

            <button className="primary" onClick={goToNextQuestion} disabled={isPaused}>
              Save & Next
            </button>
          </div>
        </section>

        <QuestionPalette
          sections={testData.sections}
          responses={responses}
          currentSectionIndex={currentSectionIndex}
          currentQuestionIndex={currentQuestionIndex}
          onJumpToQuestion={moveToQuestion}
          disabled={isPaused}
          lockedSectionIndexes={
            isSectionalMock
              ? testData.sections
                  .map((_, index) => index)
                  .filter((index) => index !== currentSectionIndex)
              : []
          }
        />
      </main>

      <div className="bottom-bar">
        <button onClick={onBack}>
          {testData.bankKind === "original" ? "Leave mock" : testData.bankAttemptId ? "Leave practice" : "Back to JSON"}
        </button>
      </div>
    </div>
  );
}

export default TestScreen;
