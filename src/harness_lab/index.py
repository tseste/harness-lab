"""Read pinned Engineering Index releases and compose task selections."""
import json
import re


CURATED_TASK = "implement"
CURATED_PERSPECTIVE = "ml"
CURATED = ("serving", "feature-parity", "monitoring-regression")
TASK_FIELDS = ("original_id", "family", "area", "domain", "task_type", "runtime", "grader")


def load_registry(directory):
    tasks, identities = {}, set()
    releases = sorted(directory.glob("*.json"))
    if not releases:
        raise ValueError(f"No Engineering Index releases found in {directory}")
    for path in releases:
        release = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(release, dict):
            raise ValueError(f"Invalid index release: {path.name}")
        source, revision = release.get("source"), release.get("revision")
        coverage, scoring, adapter = release.get("coverage"), release.get("scoring"), release.get("adapter")
        if (release.get("id") != path.stem or coverage not in ("complete", "subset")
                or adapter not in ("plain", "mlops-contract", "terminal-bench-2")
                or not isinstance(source, str) or not source.strip()
                or not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision)
                or not isinstance(scoring, str) or not scoring.strip()
                or not isinstance(release.get("tasks"), list) or not release["tasks"]):
            raise ValueError(f"Invalid index release: {path.name}")
        for task in release["tasks"]:
            if not isinstance(task, dict):
                raise ValueError(f"Invalid task entry in {path.name}")
            name, digest, tags = task.get("id"), task.get("sha256"), task.get("perspectives")
            if (not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
                    or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                    or not isinstance(tags, list) or not tags
                    or any(not isinstance(tag, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", tag)
                           for tag in tags)
                    or len(tags) != len(set(tags))
                    or any(not isinstance(task.get(key), str) or not task[key].strip() for key in TASK_FIELDS)
                    or any(key not in task or (task[key] is not None and not isinstance(task[key], str))
                           for key in ("difficulty", "split"))):
                raise ValueError(f"Invalid task entry {name!r} in {path.name}")
            identity = (source, revision, task["original_id"])
            if name in tasks or identity in identities:
                raise ValueError(f"Duplicate task ID or source identity: {name}")
            identities.add(identity)
            tasks[name] = {**task, "benchmark": path.stem, "source": source, "revision": revision, "adapter": adapter,
                           "coverage": coverage, "scoring": scoring}
    return tasks


def select(registry, *, benchmark, perspective, task, default_task):
    if benchmark is not None and benchmark not in {row["benchmark"] for row in registry.values()}:
        raise ValueError(f"Unknown benchmark: {benchmark}")
    tags = [] if perspective is None else list(dict.fromkeys(tag.strip() for tag in perspective.split(",")))
    available = {tag for row in registry.values() for tag in row["perspectives"]}
    unknown = [repr(tag) for tag in tags if tag not in available]
    if unknown:
        raise ValueError("Unknown perspective: " + ", ".join(unknown))

    scope = [name for name, row in registry.items() if benchmark is None or row["benchmark"] == benchmark]
    if task == CURATED_TASK:
        if CURATED_PERSPECTIVE not in tags:
            raise ValueError("--task implement requires --perspective ml")
        requested = CURATED
    elif task is not None:
        requested = (task,)
    elif benchmark is not None or tags:
        requested = scope
    else:
        requested = (default_task,)

    if benchmark is not None or tags:
        required_tags = set(tags)
        requested = [name for name in requested if name in scope and required_tags.issubset(registry[name]["perspectives"])]
    if not requested:
        raise ValueError("No tasks match the requested selection")
    excluded = [name for name in scope if name not in requested] if any(name in registry for name in requested) else []
    return requested, excluded, tags


def selection_plan(entries, *, benchmark, perspectives, excluded, repeats, arms):
    families = {entry.get("family", entry["id"]) for entry in entries}
    return {"benchmark": benchmark, "perspectives": perspectives, "tasks": entries,
            "excluded": excluded, "repeats": repeats, "families": len(families), "arms": arms,
            "attempts": len(entries) * repeats * len(arms),
            "subset": bool(excluded or any(entry.get("coverage") == "subset" for entry in entries))}
