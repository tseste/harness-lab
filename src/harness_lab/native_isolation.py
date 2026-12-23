"""Freeze the native Codex inputs and build narrowly mounted attempt contexts."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tomllib

from .acquisition import cache_root
from .evaluation import DATA, LOCAL_CHECKS, SOURCE_DATA, copy_input, fingerprint, inventory
from .execution import mask_mounted_directories


USER_FILES = ("AGENTS.md", "AGENTS.override.md", "config.toml", "hooks.json")
USER_DIRECTORIES = ("skills", "agents", "rules", "plugins")
PROJECT_INPUTS = (".agents/skills", ".codex/skills", ".codex/agents", ".codex/rules",
                  ".codex/config.toml", ".codex/hooks.json")
ENV_KEYS = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "HTTP_PROXY", "HTTPS_PROXY",
            "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")
SYSTEM_FILES = ("/etc/passwd", "/etc/group", "/etc/hosts", "/etc/resolv.conf",
                "/etc/nsswitch.conf", "/etc/gai.conf", "/etc/ld.so.cache")


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_context(source, target):
    """Copy one declared input and check that its bytes were stable."""
    if source.is_symlink() or not (source.is_file() or source.is_dir()):
        raise ValueError(f"Native context needs a regular file or directory: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        return copy_input(source, target)
    expected = file_hash(source)
    shutil.copy2(source, target)
    if file_hash(target) != expected:
        raise ValueError(f"Native context changed while copying: {source}")
    return expected


def project_root(cwd):
    return next((path for path in (cwd, *cwd.parents) if (path / ".git").exists()), None)


def npm_binary(wrapper):
    if sys.platform == "win32" and wrapper.suffix.lower() == ".cmd":
        wrapper = wrapper.parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if not wrapper.is_file():
            return None
    package = wrapper.parent.parent
    if wrapper.name != "codex.js" or package.name != "codex" or package.parent.name != "@openai":
        return None
    architecture = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(
        platform.machine().lower())
    target_os = {"linux": "unknown-linux-musl", "darwin": "apple-darwin", "win32": "pc-windows-msvc"}.get(
        sys.platform)
    if architecture is None or target_os is None:
        return None
    target = ("x86_64" if architecture == "x64" else "aarch64") + "-" + target_os
    dependency = f"codex-{sys.platform}-{architecture}"
    binary = "codex.exe" if sys.platform == "win32" else "codex"
    for root in (package / "node_modules" / "@openai" / dependency, package.parent / dependency, package):
        executable = root / "vendor" / target / "codex" / binary
        if executable.is_file():
            return executable.resolve()
    raise ValueError("The installed npm Codex launcher is missing its native executable")


def config(path):
    if not path.is_file():
        return {}
    with path.open("rb") as stream:
        return tomllib.load(stream)


def doc_files(settings):
    docs = {"AGENTS.md", "AGENTS.override.md"}
    fallback = settings.get("project_doc_fallback_filenames", [])
    if isinstance(fallback, list):
        docs.update(name for name in fallback if isinstance(name, str) and name not in {".", ".."}
                    and Path(name).parts == (name,))
    return docs


def mounted_source(path, mounts):
    """Translate a reported path only if its mount owns the resolved file."""
    if not path.is_absolute() or ".." in path.parts or path.name != "SKILL.md":
        return None
    for target, source in mounts:
        if path.is_relative_to(target):
            if source.is_symlink():
                return None
            for name in path.relative_to(target).parts:
                source /= name
                if source.is_symlink():
                    return None
            return source if source.is_file() else None
    return None


class NativeContext:
    def __init__(self, assets, binary, settings):
        self.bwrap = shutil.which("bwrap") if sys.platform == "linux" else None
        self.isolation = "verified" if self.bwrap else "exploratory"
        self.cwd = Path.cwd()
        self.everyday = settings["profile"] == "everyday"
        self.project = project_root(self.cwd) if self.everyday else None
        self.benchmark_cache = cache_root().resolve()
        self.home = assets / "home"
        self.home.mkdir()
        self.profile = self.home / ".codex"
        self.profile.mkdir()
        self.project_context = assets / "project"
        self.project_context.mkdir()
        self.project_mounts = {}
        self.native_auth = None

        executable = Path(binary).resolve()
        launcher_hash = file_hash(executable)
        if launcher_hash != settings["agent_binary_sha256"]:
            raise ValueError("The Codex launcher changed while preparing the evaluation")
        installed_binary = npm_binary(executable)
        self.binary = assets / "bin" / ("codex.exe" if os.name == "nt" else "codex")
        binary_hash = copy_context(installed_binary or executable, self.binary)
        if installed_binary is None and binary_hash != launcher_hash:
            raise ValueError("The Codex binary changed while preparing the evaluation")

        host_home = Path.home()
        host_profile = Path(os.environ.get("CODEX_HOME") or host_home / ".codex").expanduser()
        auth = host_profile / "auth.json"
        if auth.exists():
            self.native_auth = assets / "native-auth.json"
            copy_context(auth, self.native_auth)
            self.native_auth.chmod(0o600)
        auth_keys = set(ENV_KEYS)
        if self.everyday:
            for name in (*USER_FILES, *USER_DIRECTORIES):
                source = host_profile / name
                if source.exists():
                    self._copy_everyday_context(source, self.profile / name)
            user_skills = host_home / ".agents" / "skills"
            if user_skills.exists():
                self._copy_everyday_context(user_skills, self.home / ".agents" / "skills")
            user_settings = config(self.profile / "config.toml")
            documents = doc_files(user_settings)
            provider = user_settings.get("model_provider")
            providers = user_settings.get("model_providers", {})
            selected = providers.get(provider, {}) if isinstance(provider, str) and isinstance(providers, dict) else {}
            key = selected.get("env_key") if isinstance(selected, dict) else None
            if isinstance(key, str) and key:
                auth_keys.add(key)
            self.project_base = self.project or self.cwd
            relative = self.cwd.relative_to(self.project_base)
            layers = [self.project_base.joinpath(*relative.parts[:depth]) for depth in range(len(relative.parts) + 1)]
            for layer in layers:
                for name in PROJECT_INPUTS:
                    self._snapshot_project(layer, name)
                project_settings = config(self.project_context / layer.relative_to(self.project_base)
                                          / ".codex" / "config.toml")
                documents.update(doc_files(project_settings))
            for layer in layers:
                for name in sorted(documents):
                    self._snapshot_project(layer, name)
        else:
            self.project_base = self.cwd
        self.env = {key: os.environ[key] for key in auth_keys if key in os.environ}
        if installed_binary:
            self.env["CODEX_MANAGED_BY_NPM"] = "1"
        self.snapshot = {"home": inventory(self.home), "project": inventory(self.project_context),
                         "agent_binary_sha256": binary_hash, "project_root_marker": bool(self.project)}
        settings["context_sha256"] = fingerprint(self.snapshot)
        settings["isolation_mode"] = "bubblewrap" if self.bwrap else "native"
        settings["native_permissions"] = {"filesystem": "isolated mounts" if self.bwrap else "host access",
                                          "network": "host access"}
        if installed_binary:
            settings["native_executable_sha256"] = binary_hash

    def _copy_everyday_context(self, source, target):
        path = source.resolve()
        if path.is_relative_to(self.benchmark_cache) or self.benchmark_cache.is_relative_to(path):
            raise ValueError(f"Native context overlaps the benchmark cache: {source}")
        copy_context(source, target)

    def _snapshot_project(self, layer, name):
        path = layer / name
        if path.exists():
            if path.resolve(strict=True) != path:
                raise ValueError(f"Native project context contains a link: {path}")
            target = self.project_context / path.relative_to(self.project_base)
            self._copy_everyday_context(path, target)
            self.project_mounts[path] = target

    def workspace(self, state, isolated_workspace):
        state.mkdir()
        if self.bwrap:
            return isolated_workspace
        # Keep the copied project context in the workspace's ancestry.
        layer = self.cwd.relative_to(self.project_base)
        return state / "project" / layer / "workspace"

    def attempt(self, state, workspace, replacement=None):
        """Create a fresh context. Resolve observed paths only through its known mounts."""
        home = state / "home"
        if copy_input(self.home, home) != self.snapshot["home"]:
            raise ValueError("Frozen Codex profile changed before the attempt")
        if inventory(self.project_context) != self.snapshot["project"]:
            raise ValueError("Frozen project context changed before the attempt")
        if file_hash(self.binary) != self.snapshot["agent_binary_sha256"]:
            raise ValueError("Frozen Codex binary changed before the attempt")
        if self.native_auth is not None:
            copy_context(self.native_auth, home / ".codex" / "auth.json")
        mounts = dict(self.project_mounts)
        if replacement is not None:
            target, source, digest = replacement
            if source.is_symlink() or file_hash(source) != digest:
                raise ValueError("Frozen candidate AGENTS.md changed before the attempt")
            mounts[target] = source

        cache = home / ".cache"
        cache.mkdir()
        guest_home = Path("/home/harness-lab") if self.bwrap else home
        sandbox_env = {**self.env, "HOME": str(guest_home), "CODEX_HOME": str(guest_home / ".codex"),
                       "XDG_CONFIG_HOME": str(guest_home / ".config"), "XDG_CACHE_HOME": str(guest_home / ".cache"),
                       "XDG_DATA_HOME": str(guest_home / ".local/share"), "XDG_STATE_HOME": str(guest_home / ".local/state"),
                       "LANG": "C.UTF-8"}
        if not self.bwrap:
            # Replicate the project context above the temporary workspace for native discovery.
            project = state / "project"
            copied = []
            for destination, source in mounts.items():
                target = project / destination.relative_to(self.project_base)
                copy_context(source, target)
                copied.append((target, target))
            if self.project is not None:
                (project / ".git").mkdir(parents=True, exist_ok=True)
            sandbox_env.update(PATH=os.defpath, TMPDIR=str(state / "tmp"))
            if os.name == "nt":
                system = Path(os.environ["SystemRoot"])
                sandbox_env.update(SystemRoot=str(system), WINDIR=str(system),
                                   PATH=os.pathsep.join(map(str, (system / "System32/WindowsPowerShell/v1.0",
                                                                 system / "System32", system))))
                sandbox_env.update(USERPROFILE=str(home), TEMP=str(state / "tmp"), TMP=str(state / "tmp"))
            (state / "tmp").mkdir()
            accessible = ((workspace, workspace), (guest_home, home), *copied)
            return [str(self.binary)], sandbox_env, lambda path: mounted_source(path, accessible)

        command = [self.bwrap, "--unshare-all", "--share-net", "--die-with-parent", "--new-session",
                   "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev",
                   "--tmpfs", "/tmp"]
        system_mounts = {"/usr": Path("/usr")}
        for root in ("/bin", "/sbin", "/lib", "/lib64"):
            path = Path(root)
            if path.is_symlink():
                command += ["--symlink", os.readlink(path), root]
            elif path.is_dir():
                command += ["--ro-bind", root, root]
                system_mounts[root] = path
        for name in SYSTEM_FILES:
            if Path(name).is_file():
                command += ["--ro-bind", name, name]
        for name in ("/etc/ssl/certs", "/etc/pki/tls/certs"):
            if Path(name).is_dir():
                command += ["--ro-bind", name, name]
                system_mounts[name] = Path(name)
        # An installed wheel can live beneath the system Python runtime mount.
        programs = {DATA, SOURCE_DATA, *(path.parent for path in LOCAL_CHECKS.values())}
        for prefix in (Path("/usr/lib"), Path("/usr/local/lib")):
            for package in prefix.glob("python*/[ds]*-packages/harness_lab"):
                programs.update((package / "data" / "benchmarks", package / "local_checks"))
        for path in sorted(programs):
            if path.is_dir() and path.is_relative_to("/usr"):
                command += ["--tmpfs", str(path)]
        if self.project is not None:
            command += ["--dir", str(self.project / ".git")]
        for destination, source in mounts.items():
            command += ["--ro-bind", str(source), str(destination)]
        guest_binary = "/run/harness-lab/codex"
        command += ["--ro-bind", str(self.binary), guest_binary, "--bind", str(home), str(guest_home),
                    "--bind", str(workspace), str(workspace), "--chdir", str(workspace)]
        command += mask_mounted_directories((self.benchmark_cache,), {
            **system_mounts, **{str(target): source for target, source in mounts.items()},
            guest_binary: self.binary, str(guest_home): home, str(workspace): workspace,
        })
        command += ["--remount-ro", "/"]
        sandbox_env.update(PATH="/usr/bin:/bin:/usr/local/bin", TMPDIR="/tmp")
        command.append("--")
        try:
            subprocess.run([*command, "/usr/bin/true"], cwd=workspace, env=sandbox_env,
                           capture_output=True, check=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("The native Codex sandbox could not start with the frozen attempt mounts") from error

        accessible = ((workspace, workspace), (guest_home, home), *mounts.items())
        return [*command, guest_binary], sandbox_env, lambda path: mounted_source(path, accessible)
