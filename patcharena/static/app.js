const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

const state = { currentRun: null };

const elements = {
  repository: $("#repository"),
  task: $("#task"),
  checkCommand: $("#check-command"),
  timeout: $("#timeout"),
  aName: $("#candidate-a-name"),
  aPatch: $("#candidate-a-patch"),
  bName: $("#candidate-b-name"),
  bPatch: $("#candidate-b-patch"),
  run: $("#run-evaluation"),
  alert: $("#alert"),
  results: $("#results"),
  resultGrid: $("#result-grid"),
  verdict: $("#result-verdict"),
  commit: $("#commit-pill"),
  history: $("#history-list"),
};

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `Request failed (${response.status})`);
  return payload;
}

function showAlert(message) {
  elements.alert.textContent = message;
  elements.alert.hidden = false;
}

function hideAlert() {
  elements.alert.hidden = true;
  elements.alert.textContent = "";
}

async function loadDemo() {
  hideAlert();
  const buttons = [$("#load-demo"), $("#load-demo-top")];
  buttons.forEach((button) => (button.disabled = true));
  try {
    const demo = await api("/api/demo");
    elements.repository.value = demo.repositoryPath;
    elements.task.value = demo.task;
    elements.checkCommand.value = demo.checkCommand;
    elements.aName.value = demo.candidateA.name;
    elements.aPatch.value = demo.candidateA.patch;
    elements.bName.value = demo.candidateB.name;
    elements.bPatch.value = demo.candidateB.patch;
    $("#compare").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    showAlert(error.message);
  } finally {
    buttons.forEach((button) => (button.disabled = false));
  }
}

function requestPayload() {
  return {
    repositoryPath: elements.repository.value.trim(),
    task: elements.task.value.trim(),
    checkCommand: elements.checkCommand.value.trim(),
    timeoutSeconds: Number(elements.timeout.value),
    candidates: [
      { name: elements.aName.value.trim() || "Candidate A", patch: elements.aPatch.value },
      { name: elements.bName.value.trim() || "Candidate B", patch: elements.bPatch.value },
    ],
  };
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function statusFor(result) {
  if (!result.patch_applied) return { label: "Patch error", className: "status-error" };
  if (result.passed) return { label: "Checks passed", className: "status-pass" };
  if (result.timed_out) return { label: "Timed out", className: "status-error" };
  return { label: "Checks failed", className: "status-fail" };
}

function terminalOutput(result) {
  const chunks = [];
  if (result.error) chunks.push(`[PatchArena] ${result.error}`);
  if (result.stdout) chunks.push(result.stdout.trim());
  if (result.stderr) chunks.push(result.stderr.trim());
  if (!chunks.length) chunks.push("The check command produced no output.");
  return chunks.join("\n\n");
}

function resultCard(result, index) {
  const letter = index === 0 ? "A" : "B";
  const status = statusFor(result);
  const files = result.changed_files.length
    ? result.changed_files.map((file) => `<code>${escapeHtml(file)}</code>`).join("")
    : "<p>No changed files available.</p>";
  const exitLabel = result.exit_code === null ? "—" : result.exit_code;
  return `
    <article class="result-card">
      <div class="result-card-head">
        <div class="result-title">
          <span class="candidate-letter">${letter}</span>
          <div><strong>${escapeHtml(result.name)}</strong><small>Candidate ${letter}</small></div>
        </div>
        <span class="status ${status.className}">${status.label}</span>
      </div>
      <div class="metrics">
        <div class="metric"><b>${(result.duration_ms / 1000).toFixed(2)}s</b><span>Duration</span></div>
        <div class="metric"><b>${escapeHtml(exitLabel)}</b><span>Exit code</span></div>
        <div class="metric"><b><span class="additions">+${result.additions}</span> <span class="deletions">−${result.deletions}</span></b><span>Diff size</span></div>
      </div>
      <div class="file-list"><h4>Files changed</h4>${files}</div>
      <div class="terminal-wrap">
        <h4>Check output</h4>
        <pre class="terminal">${escapeHtml(terminalOutput(result))}</pre>
      </div>
    </article>`;
}

function verdictFor(results) {
  const [a, b] = results;
  if (a.passed && !b.passed) return "Candidate A cleared the bar.";
  if (!a.passed && b.passed) return "Candidate B cleared the bar.";
  if (a.passed && b.passed) return "Both passed. Quality breaks the tie.";
  if (!a.patch_applied && !b.patch_applied) return "Neither patch entered the arena.";
  return "Neither candidate passed every check.";
}

function renderResults(run) {
  state.currentRun = run;
  elements.verdict.textContent = verdictFor(run.results);
  elements.commit.textContent = `HEAD ${run.commit.slice(0, 8)}`;
  elements.resultGrid.innerHTML = run.results.map(resultCard).join("");
  elements.results.hidden = false;
  $("#saved-message").hidden = true;
  $("#review-form").reset();
  elements.results.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function runEvaluation() {
  hideAlert();
  elements.run.disabled = true;
  elements.run.classList.add("is-running");
  $(".button-label", elements.run).textContent = "Running both arenas…";
  try {
    const run = await api("/api/evaluate", {
      method: "POST",
      body: JSON.stringify(requestPayload()),
    });
    renderResults(run);
    await loadHistory();
  } catch (error) {
    showAlert(error.message);
    elements.alert.scrollIntoView({ behavior: "smooth", block: "center" });
  } finally {
    elements.run.disabled = false;
    elements.run.classList.remove("is-running");
    $(".button-label", elements.run).textContent = "Run both candidates";
  }
}

async function saveReview(event) {
  event.preventDefault();
  if (!state.currentRun) return;
  const winner = $("input[name='winner']:checked")?.value;
  if (!winner) {
    showAlert("Choose a winner, tie, or neither before saving your decision.");
    return;
  }
  const criteria = $$(".criteria-options input:checked").map((input) => input.value);
  const submit = $(".decision-submit");
  submit.disabled = true;
  try {
    await api("/api/reviews", {
      method: "POST",
      body: JSON.stringify({
        runId: state.currentRun.id,
        winner,
        criteria,
        rationale: $("#rationale").value.trim(),
      }),
    });
    hideAlert();
    $("#saved-message").hidden = false;
    await loadHistory();
  } catch (error) {
    showAlert(error.message);
  } finally {
    submit.disabled = false;
  }
}

function formatDate(value) {
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(value));
}

function historyItem(run, index) {
  const passing = run.results.filter((result) => result.passed).length;
  const outcome = run.review ? `Winner: ${run.review.winner}` : "Awaiting judgment";
  return `
    <article class="history-item">
      <div class="history-index">${String(index + 1).padStart(2, "0")}</div>
      <div class="history-main">
        <strong>${escapeHtml(run.task)}</strong>
        <span>${escapeHtml(run.repository)} · ${escapeHtml(run.commit.slice(0, 8))}</span>
      </div>
      <div class="history-outcome">
        <b>${escapeHtml(outcome)}</b>
        <span>${passing}/2 passed · ${formatDate(run.createdAt)}</span>
      </div>
    </article>`;
}

async function loadHistory() {
  try {
    const payload = await api("/api/runs");
    elements.history.innerHTML = payload.runs.length
      ? payload.runs.map(historyItem).join("")
      : '<div class="history-empty">No evaluations yet. Load the demo to run your first arena.</div>';
  } catch (error) {
    elements.history.innerHTML = `<div class="history-empty">${escapeHtml(error.message)}</div>`;
  }
}

$("#load-demo").addEventListener("click", loadDemo);
$("#load-demo-top").addEventListener("click", loadDemo);
elements.run.addEventListener("click", runEvaluation);
$("#review-form").addEventListener("submit", saveReview);
$("#refresh-history").addEventListener("click", loadHistory);

loadHistory();
