"use strict";

// Mirrored from benchmarks/index and checked by test_documentation.py.
const catalog = JSON.parse(document.getElementById("catalog").textContent)
  .map(([id, benchmark, tags, executable]) => ({id, benchmark, tags, executable}));

const el = id => document.getElementById(id);
const mode = el("mode");
const scope = el("scope");
const repeats = el("repeats");
const command = el("command");

function updateScopes() {
  const values = {
    task: catalog.map(task => task.id),
    benchmark: [...new Set(catalog.map(task => task.benchmark))],
    perspective: [...new Set(catalog.flatMap(task => task.tags))].sort(),
  };
  el("kind").textContent = mode.selectedOptions[0].textContent;
  scope.replaceChildren(...values[mode.value].map(value => new Option(value, value)));
  if (mode.value === "task") scope.value = "release-verification";
  if (mode.value === "perspective") scope.value = "debugging";
}

function count(n, unit) {
  return n + " " + unit + (n === 1 ? "" : "s");
}

function updatePlan() {
  const tasks = catalog.filter(task => {
    if (mode.value === "task") return task.id === scope.value;
    if (mode.value === "benchmark") return task.benchmark === scope.value;
    return task.tags.includes(scope.value);
  });
  const arms = el("change").checked ? 2 : 1;
  const n = repeats.valueAsNumber;
  const attempts = tasks.length * n * arms;
  const valid = repeats.validity.valid && Number.isSafeInteger(attempts) && attempts > 0;
  el("total").textContent = valid ? count(attempts, "attempt") : "Enter a positive whole number of repeats.";
  el("formula").textContent = valid ? [count(tasks.length, "task"), count(n, "repeat"), count(arms, "arm")].join(" × ") : "";
  command.parentElement.hidden = !valid;
  command.textContent = valid ? [
    "harness-lab eval --harness", el("host").value, "--" + mode.value, scope.value,
    ...(arms === 2 ? ["--change skill ./my-skill"] : []), "--repeats", n, "--dry-run",
  ].join(" ") : "";
  const notes = ["The preview prints a JSON plan. It downloads no tasks and calls no model."];
  if (arms === 2) notes.push("Replace ./my-skill with a local directory containing SKILL.md before previewing.");
  if (tasks.some(task => task.executable)) notes.push("Grading this selection requires Linux with bubblewrap.");
  if (arms === 2 && el("host").value === "opencode") notes.push("OpenCode comparisons are exploratory.");
  el("note").textContent = notes.join(" ");
  el("tasks").replaceChildren(...tasks.map(task => {
    const item = document.createElement("li");
    item.textContent = task.id + " · " + task.benchmark;
    return item;
  }));
}

for (const code of document.querySelectorAll("pre code")) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "Copy";
  button.setAttribute("aria-live", "polite");
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = "Copied";
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren(code);
      button.textContent = "Selected";
    }
    setTimeout(() => { button.textContent = "Copy"; }, 1800);
  });
  code.after(button);
}

el("controls").addEventListener("input", event => {
  if (event.target === mode) updateScopes();
  updatePlan();
});
updateScopes();
updatePlan();
el("controls").hidden = el("selection").hidden = false;

const links = [...document.querySelectorAll('nav a[href^="#"]')];
function highlightSection() {
  const active = links.filter(link => document.querySelector(link.hash).getBoundingClientRect().top <= 130).pop();
  for (const link of links) {
    if (link === (active || links[0])) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
}
window.addEventListener("scroll", highlightSection, {passive: true});
highlightSection();
