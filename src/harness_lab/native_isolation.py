"""Freeze the native Codex inputs and build narrowly mounted attempt contexts."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tomllib

from .acquisition import cache_root
from .evaluation import DATA, IGNORED, LOCAL_CHECKS, SOURCE_DATA, copy_input, fingerprint, inventory
from .execution import mask_mounted_directories
from .setup_layout import GUIDE_NAMES, guide_directory


USER_FILES = ("AGENTS.md", "AGENTS.override.md", "config.toml", "hooks.json")
USER_DIRECTORIES = ("skills", "agents", "rules", "plugins")
PROJECT_INPUTS = (".agents/skills", ".codex/skills", ".codex/agents", ".codex/rules",
                  ".codex/config.toml", ".codex/hooks.json")
PROJECT_GUIDES = tuple(f"{guide_directory('codex')}/{name}" for name in GUIDE_NAMES)
ENV_KEYS = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "HTTP_PROXY", "HTTPS_PROXY",
            "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")
SYSTEM_FILES = ("/etc/passwd", "/etc/group", "/etc/hosts", "/etc/resolv.conf",
                "/etc/nsswitch.conf", "/etc/gai.conf", "/etc/ld.so.cache")
SANDBOX_PATH = "/usr/bin:/bin:/usr/local/bin"
SANDBOX_HOME = Path("/home/harness-lab")
PRIVATE_NAMES = {".aws", ".azure", ".cache", ".docker", ".git", ".gnupg", ".kube", ".netrc",
                 ".npmrc", ".pypirc", ".ssh", "archived_sessions", "auth.json", "history.jsonl",
                 "session_index.jsonl", "sessions"}
BROAD_NAMES = {".config", ".local", "desktop", "documents", "downloads", "music", "pictures", "videos"}
EVIDENCE_PATH = Path(".local/state/harness-lab/evidence")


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


def private_profile_path(path):
    for name in path.parts:
        name = name.casefold()
        if (name in PRIVATE_NAMES or name == ".env" or name.startswith(".env.")
                or name.split(".", 1)[0] in {"credential", "credentials", "secret", "secrets", "token", "tokens"}
                or Path(name).suffix in {".key", ".p12", ".pem", ".pfx"}):
            return True
    return False


def overlaps(path, directories):
    return any(path.is_relative_to(directory) or directory.is_relative_to(path) for directory in directories)


class UserProfile:
    """Copy the selected user inputs, resolving links only inside approved roots."""

    def __init__(self, home, profile, benchmark_cache, protected_paths):
        self.home = home.resolve()
        self.profile = profile.resolve()
        self.roots = (self.profile, self.home)
        self.benchmark_cache = benchmark_cache
        self.protected_paths = protected_paths
        xdg_cache = os.environ.get("XDG_CACHE_HOME")
        self.user_cache = Path(xdg_cache).resolve() if xdg_cache and Path(xdg_cache).is_absolute() else self.home / ".cache"

    def check_path(self, path):
        if overlaps(path, (self.benchmark_cache,)):
            raise ValueError("the input overlaps the benchmark cache")
        if overlaps(path, self.protected_paths):
            raise ValueError("the input overlaps protected benchmark or diagnostic evidence")
        root = next((root for root in (self.home, self.profile) if path.is_relative_to(root)), None)
        if path.is_relative_to(self.user_cache) or (root is not None and private_profile_path(path.relative_to(root))):
            raise ValueError("the input points to credentials, secrets, or private state")

    def copy(self, source, target, *, directory):
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            self.copy_entry(source, target, frozenset(), directory=directory)
        except (OSError, RuntimeError, ValueError) as error:
            reason = str(error) if isinstance(error, ValueError) else "a link is broken, cyclic, or unreadable"
            raise ValueError(f"Cannot freeze everyday profile input {target.name} because {reason}. "
                             "Repair the input or use --profile clean.") from None

    def copy_entry(self, source, target, ancestors, *, directory=None):
        self.check_path(source.absolute())
        if source.is_symlink():
            self.check_path(Path(os.path.abspath(source.parent / source.readlink())))
        resolved = source.resolve(strict=True)
        self.check_path(resolved)
        root = next((root for root in self.roots if resolved.is_relative_to(root)), None)
        if root is None:
            raise ValueError("the input resolves outside HOME and CODEX_HOME")
        info = resolved.lstat()
        is_directory = stat.S_ISDIR(info.st_mode)
        if directory is not None and directory != is_directory:
            raise ValueError("the input has the wrong file type")
        if not is_directory:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("the input is a special file or hard link")
            try:
                copy_context(resolved, target)
            except ValueError:
                raise ValueError("a profile file changed while copying") from None
            return

        if resolved in ancestors:
            raise ValueError("the input contains a directory link cycle")
        if any(approved.is_relative_to(resolved) for approved in self.roots):
            raise ValueError("the input points to an entire profile or home directory")
        if source.is_symlink():
            relative = resolved.relative_to(root)
            if (resolved.name.casefold() in BROAD_NAMES
                    or (len(relative.parts) == 1 and resolved.name not in USER_DIRECTORIES
                        and not (resolved / "SKILL.md").is_file())):
                raise ValueError("the input points to a broad directory")
        target.mkdir()
        descendants = ancestors | {resolved}
        for child in sorted(resolved.iterdir()):
            if child.name not in IGNORED:
                self.copy_entry(child, target / child.name, descendants)
        shutil.copystat(resolved, target)


def attempt_path(isolated):
    if isolated:
        return SANDBOX_PATH
    if os.name == "nt":
        system = Path(os.environ["SystemRoot"])
        return os.pathsep.join(map(str, (system / "System32/WindowsPowerShell/v1.0", system / "System32", system)))
    return os.defpath


def executable_file(path):
    return path.is_file() and os.access(path, os.X_OK)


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
    def __init__(self, assets, binary, settings, *, verifiers=()):
        self.bwrap = shutil.which("bwrap") if sys.platform == "linux" else None
        self.isolation = "verified" if self.bwrap else "exploratory"
        self.cwd = Path.cwd()
        self.everyday = settings["profile"] == "everyday"
        self.project = project_root(self.cwd) if self.everyday else None
        self.benchmark_cache = cache_root().resolve()
        host_home = Path.home()
        self.protected_paths = {path.resolve() for path in (DATA, SOURCE_DATA, host_home / EVIDENCE_PATH,
                                                           *verifiers, *(path.parent for path in LOCAL_CHECKS.values()))}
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

        host_profile = Path(os.environ.get("CODEX_HOME") or host_home / ".codex").expanduser()
        auth = host_profile / "auth.json"
        if auth.exists():
            if overlaps(auth.resolve(), (self.benchmark_cache, *self.protected_paths)):
                raise ValueError("Native authentication overlaps protected benchmark or diagnostic data")
            self.native_auth = assets / "native-auth.json"
            copy_context(auth, self.native_auth)
            self.native_auth.chmod(0o600)
        auth_keys = set(ENV_KEYS)
        if self.everyday:
            user_profile = UserProfile(host_home, host_profile, self.benchmark_cache, self.protected_paths)
            for name in (*USER_FILES, *USER_DIRECTORIES):
                source = host_profile / name
                if source.is_symlink() or source.exists():
                    user_profile.copy(source, self.profile / name, directory=name in USER_DIRECTORIES)
            user_skills = host_home / ".agents" / "skills"
            if user_skills.is_symlink() or user_skills.exists():
                user_profile.copy(user_skills, self.home / ".agents" / "skills", directory=True)
            user_settings = config(self.profile / "config.toml")
            configurations = [user_settings]
            hooks = (self.profile / "hooks.json").is_file()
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
                for name in PROJECT_GUIDES:
                    self._snapshot_project(layer, name, file_only=True)
                project_settings = config(self.project_context / layer.relative_to(self.project_base)
                                          / ".codex" / "config.toml")
                configurations.append(project_settings)
                hooks = hooks or (layer / ".codex" / "hooks.json") in self.project_mounts
                documents.update(doc_files(project_settings))
            for layer in layers:
                for name in sorted(documents):
                    self._snapshot_project(layer, name)
            settings["profile_warnings"] = self.profile_warnings(configurations, hooks)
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

    def _snapshot_project(self, layer, name, *, file_only=False):
        path = layer / name
        if path.is_symlink() or path.exists():
            if path.is_symlink() or path.resolve(strict=True) != path:
                raise ValueError(f"Native project context contains a link: {path}")
            if overlaps(path, (self.benchmark_cache,)):
                raise ValueError(f"Native context overlaps the benchmark cache: {path}")
            if overlaps(path, self.protected_paths):
                raise ValueError("Native project context overlaps protected benchmark or diagnostic evidence")
            if file_only and not path.is_file():
                raise ValueError(f"Native project guide needs a regular file: {path}")
            target = self.project_context / path.relative_to(self.project_base)
            copy_context(path, target)
            self.project_mounts[path] = target

    def profile_warnings(self, configurations, hooks):
        servers = {}
        for settings in configurations:
            configured = settings.get("mcp_servers")
            if isinstance(configured, dict):
                servers.update(configured)
            hooks = hooks or bool(settings.get("hooks"))
        commands = [server["command"] for server in servers.values()
                    if isinstance(server, dict) and server.get("enabled") is not False
                    and isinstance(server.get("command"), str)]
        warnings = []
        if commands or hooks:
            warnings.append("Attempts use a restricted PATH and environment. Profile tools may depend on "
                            "host executables, files, or environment variables.")
        if any(not self._command_available(command) for command in commands):
            warnings.append("One or more configured MCP server commands could not be found in the attempt. "
                            "Use --profile clean to omit the everyday profile.")
        if hooks:
            warnings.append("Configured hooks may require dependencies outside the attempt environment.")
        return warnings

    def _command_available(self, command):
        if not command or "\x00" in command:
            return False
        path = Path(command)
        if path.is_absolute():
            return self._command_file_available(path)
        if os.path.dirname(command):
            return False
        search_path = attempt_path(self.bwrap)
        if not self.bwrap:
            return shutil.which(command, path=search_path) is not None
        return any(self._command_file_available(Path(directory) / command)
                   for directory in search_path.split(os.pathsep))

    def _command_file_available(self, path):
        if not self.bwrap:
            return executable_file(path)
        if ".." in path.parts:
            return False
        for target, source in ((SANDBOX_HOME, self.home), *self.project_mounts.items()):
            if path.is_relative_to(target):
                return executable_file(source / path.relative_to(target))
        system = tuple(Path(root) for root in ("/usr", "/bin", "/sbin", "/lib", "/lib64"))
        try:
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError):
            return False
        return (any(path.is_relative_to(root) for root in system)
                and any(resolved.is_relative_to(root) for root in system)
                and not overlaps(resolved, (self.benchmark_cache, *self.protected_paths))
                and executable_file(resolved))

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
        guest_home = SANDBOX_HOME if self.bwrap else home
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
            sandbox_env.update(PATH=attempt_path(self.bwrap), TMPDIR=str(state / "tmp"))
            if os.name == "nt":
                system = Path(os.environ["SystemRoot"])
                sandbox_env.update(SystemRoot=str(system), WINDIR=str(system))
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
        hidden = {self.benchmark_cache, *self.protected_paths}
        for prefix in (Path("/usr/lib"), Path("/usr/local/lib")):
            for package in prefix.glob("python*/[ds]*-packages/harness_lab"):
                hidden.update((package / "data" / "benchmarks", package / "local_checks"))
        if self.project is not None:
            command += ["--dir", str(self.project / ".git")]
        for destination, source in mounts.items():
            command += ["--ro-bind", str(source), str(destination)]
        guest_binary = "/run/harness-lab/codex"
        command += ["--ro-bind", str(self.binary), guest_binary, "--bind", str(home), str(guest_home),
                    "--bind", str(workspace), str(workspace), "--chdir", str(workspace)]
        hidden_roots = sorted(path for path in hidden if not any(parent in hidden for parent in path.parents))
        command += mask_mounted_directories(hidden_roots, {
            **system_mounts, **{str(target): source for target, source in mounts.items()},
            guest_binary: self.binary, str(guest_home): home, str(workspace): workspace,
        })
        command += ["--remount-ro", "/"]
        sandbox_env.update(PATH=attempt_path(self.bwrap), TMPDIR="/tmp")
        command.append("--")
        try:
            subprocess.run([*command, "/usr/bin/true"], cwd=workspace, env=sandbox_env,
                           capture_output=True, check=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("The native Codex sandbox could not start with the frozen attempt mounts") from error

        accessible = ((workspace, workspace), (guest_home, home), *mounts.items())
        return [*command, guest_binary], sandbox_env, lambda path: mounted_source(path, accessible)
