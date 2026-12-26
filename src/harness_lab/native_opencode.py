"""OpenCode native CLI, profile inputs and discovery diagnostics."""

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from .exposure import skill_exposure, skill_identity
from .native_isolation import UserProfile
from .opencode_telemetry import read_usage

NAME = "OpenCode"
PROFILE = Path(".config/opencode")
DATA = Path(".local/share/opencode")
OBSERVATIONS = ("Project instructions", "Prompt skills", "Discovered skills")
DIAGNOSTICS = ("OpenCode can list discovered skills. Its native diagnostics leave rendered instructions "
               "and skill exposure to the model unverified.")
NOTES = ("OpenCode usage comes from completed primary-session steps. Cost, when reported, is an OpenCode "
         "estimate. Timeouts count as incomplete.")
TELEMETRY = "opencode_telemetry.py"
PACKAGED_ENV = {}
# OpenCode initializes config directories with dependency metadata.
WRITABLE_PROJECT_DIRECTORIES = (".opencode",)

CONFIG_FILES = ("config.json", "opencode.json", "opencode.jsonc")
USER_DIRS = ("agent", "agents", "command", "commands", "mode", "modes", "plugin", "plugins", "skill",
             "skills", "tool", "tools", "themes", "harness-lab")
PROJECT_INPUTS = ("opencode.json", "opencode.jsonc", "AGENTS.md", "CLAUDE.md", ".agents/skills", ".claude/skills")
PROVIDER_ENV = {
    "anthropic": ("ANTHROPIC_API_KEY",),
    "azure": ("AZURE_OPENAI_API_KEY", "AZURE_RESOURCE_NAME"),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "google": ("GOOGLE_GENERATIVE_AI_API_KEY",),
    "groq": ("GROQ_API_KEY",),
    "mistral": ("MISTRAL_API_KEY",),
    "opencode": ("OPENCODE_API_KEY",),
    "opencode-go": ("OPENCODE_GO_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "xai": ("XAI_API_KEY",),
}


def npm_binary(wrapper):
    if sys.platform == "win32" and wrapper.suffix.lower() == ".cmd":
        wrapper = wrapper.parent / "node_modules/opencode-ai/bin/opencode"
        if not wrapper.is_file():
            return None
    if wrapper.name not in {"opencode", "opencode.exe"} or wrapper.parent.parent.name != "opencode-ai":
        return None
    if (cached := wrapper.with_name(".opencode")).is_file():
        return cached.resolve()
    system = {"win32": "windows"}.get(sys.platform, sys.platform)
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(
        platform.machine().lower(), platform.machine().lower())
    package = f"opencode-{system}-{arch}"
    names = [package]
    if arch == "x64":
        names.append(f"{package}-baseline")
        if system == "linux":
            try:
                if "avx2" not in Path("/proc/cpuinfo").read_text().split():
                    names.reverse()
            except OSError:
                names.reverse()
    if system == "linux":
        musl = [f"{name}-musl" for name in names]
        names = musl + names if Path("/etc/alpine-release").exists() else names + musl
    binary = "opencode.exe" if system == "windows" else "opencode"
    for parent in wrapper.parents:
        for name in names:
            if (candidate := parent / "node_modules" / name / "bin" / binary).is_file():
                return candidate.resolve()
    raise ValueError("The installed npm OpenCode launcher is missing its native executable")


def environment(_home):
    return {"OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_SHARE": "1"}


def version(binary):
    with tempfile.TemporaryDirectory(prefix="harness-lab-opencode-version-") as directory:
        home = Path(directory)
        env = {**environment(home), "HOME": str(home), "USERPROFILE": str(home),
               "PATH": os.defpath, "XDG_CONFIG_HOME": str(home / ".config"),
               "XDG_CACHE_HOME": str(home / ".cache"), "XDG_DATA_HOME": str(home / ".local/share"),
               "XDG_STATE_HOME": str(home / ".local/state")}
        if os.name == "nt":
            env["SystemRoot"] = os.environ["SystemRoot"]
        return subprocess.check_output([str(binary), "--version"], env=env, cwd=home, text=True, timeout=15).strip()


def options(settings):
    flags = ["--model", settings["model"]]
    if variant := settings["model_variant"]:
        flags += ["--variant", variant]
    return flags


def execution_result(events, status):
    usage = read_usage(events, completed=status == "completed")
    session_error = usage.pop("session_error")
    if status == "completed" and session_error:
        status = "error"
    return {"status": status, **usage}


def command(cli, options):
    return [*cli, "run", "--format", "json", *options]


def _xdg_root(name, default):
    root = Path(os.environ.get(name) or default).expanduser()
    return root if root.is_absolute() else default


def freeze_profile(context, settings, host_home, layers):
    provider = settings["model"].split("/", 1)[0]
    auth_keys = {*context.env_keys, *PROVIDER_ENV.get(provider, ())}
    data = _xdg_root("XDG_DATA_HOME", host_home / DATA.parent) / "opencode"
    context.freeze_auth(data / "auth.json", DATA / "auth.json", select_provider=provider)
    if context.everyday:
        host_profile = _xdg_root("XDG_CONFIG_HOME", host_home / PROFILE.parent) / "opencode"
        user = UserProfile(host_home, host_profile, context.benchmark_cache, context.protected_paths,
                           source_roots="HOME and the OpenCode config directory")
        for name in (*CONFIG_FILES, "AGENTS.md", *USER_DIRS):
            source = host_profile / name
            if source.is_symlink() or source.exists():
                user.copy(source, context.profile / name, directory=name in USER_DIRS)
        for name in (".agents/skills", ".claude/skills", ".claude/CLAUDE.md"):
            source = host_home / name
            if source.is_symlink() or source.exists():
                user.copy(source, context.home / name, directory=name.endswith("/skills"))
        for layer in layers:
            for name in PROJECT_INPUTS:
                context._snapshot_project(layer, name, file_only=not name.endswith("/skills"))
            for name in (*CONFIG_FILES[1:], *USER_DIRS):
                context._snapshot_project(layer, f".opencode/{name}", file_only=name in CONFIG_FILES)
        settings["profile_warnings"] = [
            "The OpenCode profile uses a restricted PATH and environment. Tools, plugins and instructions "
            "may depend on files or environment variables outside the frozen context."
        ]
    return {key: os.environ[key] for key in auth_keys if key in os.environ}


def observe(cli, workspace, _options, selected_instructions=None, *, env=None, source_path=None,
            candidate_skill=None):
    observed = dict.fromkeys(OBSERVATIONS)
    if selected_instructions is not None:
        observed["Selected AGENTS.md"] = None
    entries = None
    try:
        result = subprocess.run([*cli, "debug", "skill"], cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=8, check=True)
        data = json.loads(result.stdout)
        if isinstance(data, list) and all(
            isinstance(item, dict) and all(isinstance(item.get(key), str) and item[key]
                                           for key in ("name", "location")) for item in data
        ):
            entries = [dict(name=item["name"], path=item["location"], scope="discovered", enabled=True)
                       for item in data]
            skills = [skill_identity(entry, workspace, source_path) for entry in entries]
            observed["Discovered skills"] = tuple(sorted({
                f"{skill['name']} ({skill['scope']}, {skill['path']})"
                + (f" (SHA-256 {skill['sha256']})" if skill["sha256"] else "")
                for skill in skills
            }))
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        pass
    exposure = None
    if candidate_skill is not None:
        exposure = skill_exposure(candidate_skill["name"], candidate_skill["sha256"], entries, None, workspace,
                                  source_path=source_path, expected_path=candidate_skill["expected_path"])
    return observed, exposure
