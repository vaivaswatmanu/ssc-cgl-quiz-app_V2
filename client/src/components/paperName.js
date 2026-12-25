export function paperName(paper) {
  const date =
    paper.exam_date &&
    new Date(paper.exam_date + "T00:00:00").toLocaleDateString("en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  return [paper.exam, paper.tier && "Tier " + paper.tier, date, paper.shift_label || (paper.shift && 'Shift ' + paper.shift), paper.language]
    .filter(Boolean)
    .join(" · ") || paper.id;
}
