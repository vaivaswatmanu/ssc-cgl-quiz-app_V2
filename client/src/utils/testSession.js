/** Pure test state transitions. Events supply timestamps so timer ticks and
 * navigation always charge the same active question, even after a delayed tick. */
export function initialSession(test, now = Date.now()) {
  const responses = Object.fromEntries(
    test.sections.flatMap((s) =>
      s.questions.map(({ questionId }) => [
        questionId,
        {
          questionId,
          selectedOptionId: null,
          markedForReview: false,
          visited: false,
          visitCount: 0,
          timeSpentSeconds: 0,
        },
      ]),
    ),
  );
  return visit(
    {
      test,
      responses,
      start: now,
      elapsed: 0,
      sectionStart: 0,
      sectionTimings: {},
      sectional:
        test.mode === "mock" && test.timer.mode === "sectional" && test.timer.type !== "none",
      limit:
        test.timer.type === "strict"
          ? Math.max(1, Math.round(test.timer.durationMinutes * 60))
          : null,
      pauseCount: 0,
      pausedAt: null,
      pausedMs: 0,
      submission: null,
    },
    0,
    0,
  );
}

function current(state) {
  return state.test.sections[state.section].questions[state.index].questionId;
}

function update(state, changes) {
  const id = current(state);
  return {
    ...state,
    responses: { ...state.responses, [id]: { ...state.responses[id], ...changes } },
  };
}

function visit(state, section, index) {
  const next = { ...state, section, index };
  return update(next, { visited: true, visitCount: next.responses[current(next)].visitCount + 1 });
}

function finish(state, now, autoSubmitted) {
  const submittedAt = new Date(now).toISOString();
  if (state.sectional) {
    const { sectionId, sectionName } = state.test.sections[state.section];
    const timing = {
      sectionId,
      sectionName,
      submittedAt,
      autoSubmitted,
      timeLimitSeconds: state.limit ?? 0,
      timeTakenSeconds: state.elapsed - state.sectionStart,
    };
    state = { ...state, sectionTimings: { ...state.sectionTimings, [sectionId]: timing } };
    if (state.section + 1 < state.test.sections.length) {
      return visit({ ...state, sectionStart: state.elapsed }, state.section + 1, 0);
    }
  }
  return {
    ...state,
    submission: {
      responses: state.responses,
      submittedAt,
      totalTimeSeconds: state.elapsed,
      timerType: state.test.timer.type,
      autoSubmitted,
      pauseCount: state.pauseCount,
      totalPausedSeconds: Math.round(state.pausedMs / 1000),
      sectionTimings: state.sectionTimings,
    },
  };
}

function advance(state, now) {
  const origin = state.start + state.pausedMs;
  const target = Math.floor((now - origin) / 1000);
  while (!state.submission && state.elapsed < target) {
    const deadline = state.limit == null ? Infinity : state.sectionStart + state.limit;
    const elapsed = Math.min(target, deadline);
    const previous = state.responses[current(state)].timeSpentSeconds;
    state = update(
      { ...state, elapsed },
      { timeSpentSeconds: previous + (elapsed - state.elapsed) },
    );
    if (elapsed === deadline) state = finish(state, origin + elapsed * 1000, true);
  }
  return state;
}

export function sessionReducer(previous, action) {
  if (previous.submission) return previous;
  const { now, type } = action;
  if (previous.pausedAt !== null) {
    if (type !== "resume") return previous;
    return {
      ...previous,
      pausedAt: null,
      pausedMs: previous.pausedMs + Math.max(0, now - previous.pausedAt),
    };
  }
  const state = advance(previous, now);
  // A confirmation dialog or a sleeping tab can cross a deadline. Never apply
  // the previous section's click to the next question.
  if (state.submission || state.section !== previous.section) return state;
  switch (type) {
    case "move":
      if (state.sectional && action.section !== state.section) return state;
      if (!state.test.sections[action.section]?.questions[action.index]) return state;
      return visit(state, action.section, action.index);
    case "select":
      return update(state, { selectedOptionId: action.value });
    case "mark":
      return update(state, { markedForReview: !state.responses[current(state)].markedForReview });
    case "pause":
      return { ...state, pauseCount: state.pauseCount + 1, pausedAt: now };
    case "finish":
      return finish(state, now, false);
    default:
      return state;
  }
}
