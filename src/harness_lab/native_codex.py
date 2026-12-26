"""Codex native CLI execution and startup observations."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess

from . import __version__
from .codex_telemetry import read_usage
from .exposure import prompt_skill_paths, skill_exposure, skill_identity
from .native_isolation import UserProfile, config, doc_files, npm_binary
from .setup_layout import GUIDE_NAMES, guide_directory

NAME = "Codex"
NOTES = "Token totals use counts reported by Codex. Timeouts count as incomplete."
DIAGNOSTICS = "Codex startup diagnostics expose prompt skills and discoveries from its skill registry."
OBSERVATIONS = ("Project instructions", "Prompt skills", "Discovered skills", "Hooks", "Local plugins")
TELEMETRY = "codex_telemetry.py"
PACKAGED_ENV = {"CODEX_MANAGED_BY_NPM": "1"}
WRITABLE_PROJECT_DIRECTORIES = ()


def options(settings):
    return ["-c", "model=" + json.dumps(settings["model"]),
            "-c", "model_reasoning_effort=" + json.dumps(settings["reasoning_effort"])]


def execution_result(events, status):
    return {"status": status, **read_usage(events)}


def command(cli, options):
    return [*cli, "exec", "--ephemeral", "--json", "--color", "never", "--skip-git-repo-check",
            *options, "-"]


async def config_observations(codex, workspace, overrides, *, env=None):
    """Ask the installed Codex for its view of skills, hooks, and local plugins."""
    cwd = str(workspace)
    queries = {
        1: ("skills/list", {"cwds": [cwd]}),
        2: ("hooks/list", {"cwds": [cwd]}),
        3: ("plugin/list", {"cwds": [cwd], "marketplaceKinds": ["local"]}),
    }
    messages = [
        {"id": 0, "method": "initialize",
         "params": {"clientInfo": {"name": "harness_lab", "version": __version__},
                    "capabilities": {"experimentalApi": True}}},
        {"method": "initialized"},
        *({"id": key, "method": method, "params": params} for key, (method, params) in queries.items()),
    ]
    results = {}
    seen = set()
    try:
        process = await asyncio.create_subprocess_exec(
            *codex, "app-server", *overrides, cwd=workspace, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024,
        )
    except OSError:
        return results
    try:
        async with asyncio.timeout(8):
            process.stdin.write("".join(json.dumps(message) + "\n" for message in messages).encode())
            await process.stdin.drain()
            while len(seen) < len(queries):
                line = await process.stdout.readline()
                if not line:
                    break
                message = json.loads(line)
                if not isinstance(message, dict):
                    continue
                key = message.get("id")
                if key in queries:
                    seen.add(key)
                    if isinstance(message.get("result"), dict):
                        results[key] = message["result"]
    except (OSError, TimeoutError, ValueError):
        pass
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.communicate()
    return results


def skill_description(skill):
    description = f"{skill['name']} ({skill['scope']}, {skill['path']})"
    if skill["sha256"]:
        description += f" (SHA-256 {skill['sha256']})"
    return description


def observe(codex, workspace, overrides, selected_instructions=None, *, env=None, source_path=None,
            candidate_skill=None):
    observed = dict.fromkeys(OBSERVATIONS)
    prompt = entries = None
    if selected_instructions is not None:
        observed["Selected AGENTS.md"] = None
    try:
        result = subprocess.run([*codex, "debug", "prompt-input", *overrides], cwd=workspace, env=env,
                                capture_output=True, timeout=8, check=True)
        messages = json.loads(result.stdout)
        if not isinstance(messages, list):
            raise ValueError("Invalid Codex prompt diagnostics")
        texts = [part["text"] for message in messages for part in message.get("content", [])
                 if part.get("type") == "input_text" and isinstance(part.get("text"), str)]
        instructions = [text.partition("\n")[2] for text in texts if text.startswith("# AGENTS.md instructions")]
        observed["Project instructions"] = tuple(
            "AGENTS.md context (SHA-256 " + hashlib.sha256(text.encode()).hexdigest() + ")" for text in instructions)
        if selected_instructions is not None:
            selected = selected_instructions.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
            digest = hashlib.sha256(selected_instructions).hexdigest()
            if selected:
                marker = "\n" + selected + "\n"
                matched = any(marker in "\n" + text.replace("\r\n", "\n") + "\n" for text in instructions)
                state = "Full text observed" if matched else "Full text absent from rendered instructions"
            else:
                state = "Selected file contains no instruction text"
            observed["Selected AGENTS.md"] = (f"{state} (SHA-256 {digest})",)
        prompt = prompt_skill_paths(texts, workspace)
        observed["Prompt skills"] = tuple(sorted({name for name, _ in prompt}))
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        pass

    discovered = asyncio.run(config_observations(codex, workspace, overrides, env=env))
    data = discovered.get(1, {}).get("data")
    if isinstance(data, list) and data and all(
        isinstance(entry, dict) and isinstance(entry.get("skills"), list)
        and entry.get("cwd", str(workspace)) == str(workspace)
        and all(isinstance(skill, dict) and isinstance(skill.get("name"), str)
                and isinstance(skill.get("enabled"), bool) for skill in entry["skills"])
        for entry in data
    ):
        listed_skills = [skill for entry in data for skill in entry["skills"]]
        observed["Discovered skills"] = tuple(sorted({
            skill_description(skill_identity(skill, workspace, source_path))
            for skill in listed_skills
            if skill["enabled"] and all(isinstance(skill.get(key), str) and skill[key] for key in ("path", "scope"))
        }))
        if not any(entry.get("errors") for entry in data):
            entries = listed_skills
    if "data" in discovered.get(2, {}):
        observed["Hooks"] = tuple(sorted({
            f"{hook['eventName']} ({hook['sourcePath']}, {hook['trustStatus']}, SHA-256 {hook['currentHash']})"
            for entry in discovered[2]["data"] for hook in entry.get("hooks", []) if hook.get("enabled")
        }))
    if "marketplaces" in discovered.get(3, {}):
        observed["Local plugins"] = tuple(sorted({
            f"{plugin['id']} ({plugin['version']})" if plugin.get("version") else plugin["id"]
            for market in discovered[3]["marketplaces"] for plugin in market.get("plugins", [])
            if plugin.get("installed") and plugin.get("enabled")
        }))
    exposure = None
    if candidate_skill is not None:
        exposure = skill_exposure(candidate_skill["name"], candidate_skill["sha256"], entries, prompt, workspace,
                                  source_path=source_path, expected_path=candidate_skill["expected_path"])
    return observed, exposure


USER_FILES = ("AGENTS.md", "AGENTS.override.md", "config.toml", "hooks.json")
USER_DIRECTORIES = ("skills", "agents", "rules", "plugins")
PROJECT_INPUTS = (".agents/skills", ".codex/skills", ".codex/agents", ".codex/rules",
                  ".codex/config.toml", ".codex/hooks.json")
PROJECT_GUIDES = tuple(f"{guide_directory('codex')}/{name}" for name in GUIDE_NAMES)
PROFILE = Path(".codex")


def environment(guest_home):
    return {"CODEX_HOME": str(guest_home / PROFILE)}


def freeze_profile(context, settings, host_home, layers):
    host_profile = Path(os.environ.get("CODEX_HOME") or host_home / ".codex").expanduser()
    context.freeze_auth(host_profile / "auth.json", PROFILE / "auth.json")
    auth_keys = {*context.env_keys, "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"}
    if context.everyday:
        user_profile = UserProfile(host_home, host_profile, context.benchmark_cache, context.protected_paths)
        for name in (*USER_FILES, *USER_DIRECTORIES):
            source = host_profile / name
            if source.is_symlink() or source.exists():
                user_profile.copy(source, context.profile / name, directory=name in USER_DIRECTORIES)
        user_skills = host_home / ".agents" / "skills"
        if user_skills.is_symlink() or user_skills.exists():
            user_profile.copy(user_skills, context.home / ".agents" / "skills", directory=True)
        user_settings = config(context.profile / "config.toml")
        configurations = [user_settings]
        hooks = (context.profile / "hooks.json").is_file()
        documents = doc_files(user_settings)
        provider = user_settings.get("model_provider")
        providers = user_settings.get("model_providers", {})
        selected = providers.get(provider, {}) if isinstance(provider, str) and isinstance(providers, dict) else {}
        key = selected.get("env_key") if isinstance(selected, dict) else None
        if isinstance(key, str) and key:
            auth_keys.add(key)
        for layer in layers:
            for name in PROJECT_INPUTS:
                context._snapshot_project(layer, name)
            for name in PROJECT_GUIDES:
                context._snapshot_project(layer, name, file_only=True)
            project_settings = config(context.project_context / layer.relative_to(context.project_base)
                                      / ".codex" / "config.toml")
            configurations.append(project_settings)
            hooks = hooks or (layer / ".codex" / "hooks.json") in context.project_mounts
            documents.update(doc_files(project_settings))
        for layer in layers:
            for name in sorted(documents):
                context._snapshot_project(layer, name)
        settings["profile_warnings"] = context.profile_warnings(configurations, hooks)
    return {key: os.environ[key] for key in auth_keys if key in os.environ}
