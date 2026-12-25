import { useState } from "react";
import { imageSource } from "../utils/api";

function Figure({ image, alt }) {
  const [failed, setFailed] = useState(false);
  const src = imageSource(image);
  if (!src || failed)
    return (
      <span className="image-missing" role="alert">
        {alt} unavailable
      </span>
    );
  return (
    <img
      className="pyq-image"
      src={src}
      alt={alt}
      onError={() => setFailed(true)}
      onLoad={(e) => {
        e.currentTarget.width = Math.ceil(e.currentTarget.naturalWidth * 0.62);
      }}
    />
  );
}

export function QuestionContent({ question }) {
  return (
    <>
      {question.passage && (
        <aside className="pyq-passage">
          <strong>Shared passage</strong>
          <p>{question.passage.content}</p>
        </aside>
      )}
      {question.questionText && <p className="question-text">{question.questionText}</p>}
      {question.images?.map((image, i) => (
        <Figure key={image} image={image} alt={"Question figure " + (i + 1)} />
      ))}
    </>
  );
}

export function ChoiceContent({ option }) {
  return (
    <span className="choice-content">
      {option.text}
      {option.image && (
        <Figure key={option.image} image={option.image} alt={"Option " + option.id} />
      )}
    </span>
  );
}
