import { QuestionContent, ChoiceContent } from "./QuestionContent";

function QuestionView({
  question,
  questionNumber,
  totalQuestions,
  selectedOptionId,
  onSelectOption,
  disabled = false,
}) {
  return (
    <div className="question-card">
      <div className="question-top-row">
        <h2>
          Question {questionNumber} of {totalQuestions}
          {question.sourceNumber && (
            <small className="source-number">Source Q{question.sourceNumber}</small>
          )}
        </h2>
      </div>

      <QuestionContent question={question} />

      <div className="options-list">
        {question.options.map((option) => {
          const isSelected = selectedOptionId === option.id;

          return (
            <button
              key={option.id}
              className={`option-btn ${isSelected ? "selected" : ""}`}
              onClick={() => onSelectOption(option.id)}
              disabled={disabled}
            >
              <span className="option-id">{option.id}</span>
              <ChoiceContent option={option} />
            </button>
          );
        })}
      </div>
    </div>
  );
}

export default QuestionView;
