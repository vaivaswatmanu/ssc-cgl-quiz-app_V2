const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:5000/api";

export function imageSource(src) {
  if (typeof src !== "string") return null;
  if (/^\/papers\/attempts\/[\w-]+\/assets\/[\w-]+$/.test(src)) return API_BASE_URL + src;
  return src.startsWith("data:image/png;base64,") ? src : null;
}

async function bank(path, body) {
  const response = await fetch(
    API_BASE_URL + "/papers" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  if (response.status === 204) return;
  const result = await response.json();
  if (!response.ok) throw new Error(result.message || "Question bank request failed.");
  return result;
}

export const getPapers = () => bank("");
export const getOverview = () => bank("/overview");
export const getAnalytics = (subject) => bank("/analytics?subject=" + encodeURIComponent(subject));
export const getPracticeOptions = (filters) => bank("/custom/options", { filters });
export const startCustom = (settings) => bank("/custom/generate", settings);
export const startOriginal = (id) => bank("/" + encodeURIComponent(id) + "/original", { confirmed: true });
export const saveAllocations = (changes, targets) => bank("/allocate", { confirmed: true, changes, targets });
export const startPaper = (id, settings) => bank("/" + encodeURIComponent(id) + "/start", settings);
export const abandonPaper = (id) => bank("/attempts/" + encodeURIComponent(id) + "/abandon", {});
export const submitPaper = (test, submission) =>
  bank("/attempts/" + encodeURIComponent(test.bankAttemptId) + "/submit", {
    timer: test.timer,
    positive: test.marking.correct,
    penalty: -test.marking.wrong,
    submission,
  });

export async function saveAttemptToBackend({ questions, submission, summary }) {
  const response = await fetch(`${API_BASE_URL}/attempts/save`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      questions,
      submission,
      summary,
    }),
  });

  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.message || "Failed to save attempt.");
  }

  return data;
}

export async function getAttemptsByMode(mode) {
  const response = await fetch(`${API_BASE_URL}/attempts?mode=${mode}`);
  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.message || "Failed to fetch attempts.");
  }

  return data.data;
}

export async function getAttemptByFolder(mode, folderName) {
  const response = await fetch(
    `${API_BASE_URL}/attempts/${mode}/${encodeURIComponent(folderName)}`,
  );

  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.message || "Failed to open attempt.");
  }

  return data.data;
}

export async function deleteAttemptByFolder(mode, folderName) {
  const response = await fetch(
    `${API_BASE_URL}/attempts/${mode}/${encodeURIComponent(folderName)}`,
    {
      method: "DELETE",
    },
  );

  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.message || "Failed to delete attempt.");
  }

  return data;
}
