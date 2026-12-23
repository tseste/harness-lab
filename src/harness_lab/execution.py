"""Run Codex with a fresh filesystem and inference-only network mediation.

The host relay retains provider credentials. The agent sees a loopback Responses
endpoint, connected to the relay through a Unix socket, and no host network.
Only inline text/opaque reasoning history and native function/custom tools cross
that relay. Provider-hosted tools, typed media, external schema references and
stored conversation/response references are rejected before contacting upstream.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import http.server
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ALLOWED_PATHS = frozenset({'/responses', '/responses/compact'})
MAX_BODY = 16 * 1024 * 1024
MAX_AGENT_OUTPUT = 4 * 1024 * 1024
REQUEST_KEYS = frozenset({
    'model', 'instructions', 'input', 'tools', 'tool_choice', 'parallel_tool_calls',
    'reasoning', 'store', 'stream', 'include', 'prompt_cache_key', 'client_metadata',
    'text', 'max_output_tokens',
})


def _fields(value, allowed):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError('Unsupported inference request fields')


def _text_content(value, *, summary=False):
    if isinstance(value, str):
        return
    if not isinstance(value, list):
        raise ValueError('Only inline text content is permitted')
    for part in value:
        _fields(part, {'type', 'text', 'annotations'})
        kinds = {'summary_text', 'reasoning_text'} if summary else {'input_text', 'output_text'}
        if (part.get('type') not in kinds or not isinstance(part.get('text'), str)
                or part.get('annotations', []) != []):
            raise ValueError('Only inline text content is permitted')


def validate_request(body, model):
    """Accept inline native Codex history, never provider-hosted capabilities.

    URLs occurring in ordinary source/instruction text are inert text. Typed media,
    file references, stored response/conversation references and hosted tools are
    excluded. Function/custom calls are executed by the isolated CLI, not provider.
    """
    _fields(body, REQUEST_KEYS)
    if body.get('model') != model or body.get('store', False) is not False:
        raise ValueError('Inference must use the configured model without stored state')
    for key in ('stream', 'parallel_tool_calls'):
        if key in body and not isinstance(body[key], bool):
            raise ValueError('Inference flags must be booleans')
    if 'max_output_tokens' in body and (type(body['max_output_tokens']) is not int or body['max_output_tokens'] < 1):
        raise ValueError('Invalid inference token limit')
    for key in ('instructions', 'prompt_cache_key'):
        if key in body and not isinstance(body[key], str):
            raise ValueError('Expected inline inference text')
    if body.get('include', []) not in ([], ['reasoning.encrypted_content']):
        raise ValueError('Unsupported inference include')
    if 'client_metadata' in body and (not isinstance(body['client_metadata'], dict) or
            not all(isinstance(k, str) and isinstance(v, str) for k, v in body['client_metadata'].items())):
        raise ValueError('Metadata must be inline strings')
    if 'reasoning' in body:
        _fields(body['reasoning'], {'effort', 'summary'})
        if ('effort' in body['reasoning'] and body['reasoning']['effort'] not in
                ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')):
            raise ValueError('Unsupported reasoning effort')
        if ('summary' in body['reasoning'] and body['reasoning']['summary'] not in
                ('auto', 'concise', 'detailed', 'none')):
            raise ValueError('Unsupported reasoning summary')
    if 'text' in body:
        _fields(body['text'], {'verbosity', 'format'})
        if 'verbosity' in body['text'] and body['text']['verbosity'] not in ('low', 'medium', 'high'):
            raise ValueError('Unsupported text verbosity')
        if 'format' in body['text'] and body['text']['format'] != {'type': 'text'}:
            raise ValueError('Only plain text response formatting is supported')
    tools = body.get('tools', [])
    if not isinstance(tools, list):
        raise ValueError('Tools must be native function/custom definitions')
    for tool in tools:
        _fields(tool, {'type', 'name', 'description', 'strict', 'parameters', 'format'})
        if tool.get('type') not in {'function', 'custom'} or not isinstance(tool.get('name'), str):
            raise ValueError('Provider-hosted tools are forbidden')
        if tool['type'] == 'function':
            if 'format' in tool or not isinstance(tool.get('parameters'), dict):
                raise ValueError('Invalid native function tool')
            # External JSON schema references could cause provider-side retrieval.
            pending = [tool['parameters']]
            while pending:
                value = pending.pop()
                if isinstance(value, dict):
                    for reference in ('$ref', '$dynamicRef', '$schema', '$id'):
                        if reference in value and (not isinstance(value[reference], str) or not value[reference].startswith('#')):
                            raise ValueError('External schema references are forbidden')
                    pending.extend(value.values())
                elif isinstance(value, list):
                    pending.extend(value)
        elif 'parameters' in tool or 'strict' in tool:
            raise ValueError('Invalid native custom tool')
        elif 'format' in tool:
            _fields(tool['format'], {'type', 'syntax', 'definition'})
            if tool['format'] == {'type': 'text'}:
                pass
            elif (tool['format'].get('type') != 'grammar' or
                  tool['format'].get('syntax') not in ('lark', 'regex') or
                  not isinstance(tool['format'].get('definition'), str)):
                raise ValueError('Unsupported custom tool format')
    choice = body.get('tool_choice', 'auto')
    if isinstance(choice, dict):
        _fields(choice, {'type', 'name'})
        if choice.get('type') not in {'function', 'custom'} or not isinstance(choice.get('name'), str):
            raise ValueError('Provider-hosted tool selection is forbidden')
    elif choice not in {'auto', 'none', 'required'}:
        raise ValueError('Unsupported tool selection')
    history = body.get('input', [])
    if isinstance(history, str):
        return
    if not isinstance(history, list):
        raise ValueError('Inference history must be inline')
    for item in history:
        if not isinstance(item, dict):
            raise ValueError('Invalid inference history item')
        kind = item.get('type')
        if kind == 'message':
            _fields(item, {'type', 'id', 'role', 'content', 'status', 'phase'})
            if item.get('role') not in {'system', 'developer', 'user', 'assistant'}:
                raise ValueError('Unsupported message role')
            _text_content(item.get('content'))
        elif kind in {'function_call', 'custom_tool_call'}:
            payload = 'arguments' if kind == 'function_call' else 'input'
            _fields(item, {'type', 'id', 'call_id', 'name', payload, 'status'})
            if not isinstance(item.get(payload), str) or not isinstance(item.get('name'), str):
                raise ValueError('Tool calls must be inline text')
        elif kind in {'function_call_output', 'custom_tool_call_output'}:
            _fields(item, {'type', 'id', 'call_id', 'output', 'status'})
            _text_content(item.get('output'))
        elif kind in {'reasoning', 'compaction'}:
            _fields(item, {'type', 'id', 'summary', 'content', 'encrypted_content', 'status'})
            if not any(key in item for key in ('summary', 'content', 'encrypted_content')):
                raise ValueError('Stored reasoning references are forbidden')
            for key in ('summary', 'content'):
                if key in item:
                    _text_content(item[key], summary=True)
            if 'encrypted_content' in item and not isinstance(item['encrypted_content'], str):
                raise ValueError('Reasoning must be inline')
        else:
            raise ValueError('Remote references, media and hosted tool items are forbidden')


def collect_agent_output(profile: Path, output: Path):
    """Read an untrusted final artifact without following links or blocking on FIFOs."""
    try:
        descriptor = os.open(profile / 'agent-output.md', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return
    except OSError:
        raise ValueError('Agent output must be a regular file, without a symlink') from None
    with os.fdopen(descriptor, 'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError('Agent output must be a regular file')
        content = source.read(MAX_AGENT_OUTPUT + 1)
    if len(content) > MAX_AGENT_OUTPUT:
        raise ValueError('Agent output exceeds the 4 MiB artifact limit')
    (output / 'agent-output.md').write_bytes(content)


def mask_mounted_directories(directories, mounts: dict[str, Path]) -> list[str]:
    """Hide host directories at the guest paths where mounts would expose them."""
    hidden = [directory.resolve() for directory in directories if directory.is_dir()]
    masks = []
    for destination, source in mounts.items():
        root = source.resolve()
        for directory in hidden:
            if directory.is_relative_to(root):
                masks += ['--tmpfs', str(Path(destination) / directory.relative_to(root))]
    return masks


def sandbox_command(*, workspace: Path, profile: Path,
                    readonly_mounts: dict[str, Path] | None = None,
                    writable_mounts: dict[str, Path] | None = None) -> list[str]:
    """Return a fail-closed bubblewrap prefix with no inherited host environment."""
    from .acquisition import cache_root

    if not shutil.which('bwrap'):
        raise ValueError('This backend requires bubblewrap with working user/network namespaces')
    command = [shutil.which('bwrap'), '--unshare-all', '--die-with-parent', '--new-session',
               '--cap-drop', 'ALL', '--ro-bind', '/usr', '/usr',
               '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
               '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev',
               '--tmpfs', '/tmp', '--dir', '/home', '--dir', '/etc',
               '--bind', str(workspace.resolve()), '/workspace',
               '--bind', str(profile.resolve()), '/home/agent',
               '--chdir', '/workspace', '--clearenv',
               '--setenv', 'PATH', '/usr/bin:/bin',
               '--setenv', 'HOME', '/home/agent',
               '--setenv', 'CODEX_HOME', '/home/agent/.codex',
               '--setenv', 'XDG_CONFIG_HOME', '/home/agent/.config',
               '--setenv', 'XDG_CACHE_HOME', '/home/agent/.cache',
               '--setenv', 'LANG', 'C.UTF-8']
    for flag, mounts in (('--ro-bind', readonly_mounts), ('--bind', writable_mounts)):
        for destination, source in (mounts or {}).items():
            target = Path(destination)
            if not target.is_absolute() or '..' in target.parts:
                raise ValueError(f'Invalid sandbox mount target: {destination}')
            command += [flag, str(source.resolve()), destination]
    # Mounts can expose the benchmark cache, installed task data, and verifier code.
    package = Path(__file__).resolve().parent
    hidden = (package / 'data' / 'benchmarks', package / 'local_checks',
              package.parent.parent / 'benchmarks', cache_root())
    mounts = {'/usr': Path('/usr'), '/workspace': workspace, '/home/agent': profile,
              **(readonly_mounts or {}), **(writable_mounts or {})}
    command += mask_mounted_directories(hidden, mounts)
    return command


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Handler(http.server.BaseHTTPRequestHandler):
    # Explicitly avoid logging provider errors or request content to host stderr.
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path not in ALLOWED_PATHS:
            self.send_error(403, 'Only inference requests are allowed')
            return
        try:
            length = int(self.headers.get('Content-Length', '-1'))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.send_error(413, 'A bounded Content-Length is required')
            return
        body = self.rfile.read(length)
        try:
            response, observation = self.server.forward(self.path, body)
            with response:
                if observation is not None:
                    observation.start(response.status, response.headers)
                self.send_response(response.status)
                for name in ('Content-Type', 'Content-Length'):
                    if response.headers.get(name):
                        self.send_header(name, response.headers[name])
                self.send_header('Connection', 'close')
                self.end_headers()
                while chunk := response.read1(65536):
                    if observation is not None:
                        observation.feed(chunk)
                    self.wfile.write(chunk)
                    self.wfile.flush()
                if observation is not None:
                    observation.finish()
        except (OSError, urllib.error.URLError, http.client.HTTPException):
            # Never include upstream exception strings: they can contain auth URLs.
            if not self.wfile.closed:
                with contextlib.suppress(OSError):
                    self.send_error(502, 'Inference transport failed')

    def do_GET(self):
        self.send_error(403, 'Only inference requests are allowed')


class _UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost', timeout=600)
        self.socket_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


@contextlib.contextmanager
def inference_relay(socket_path: Path, endpoint: str, headers: dict[str, str], model: str, *,
                    observe_first=None, response_telemetry=None):
    """Expose only fixed POST routes to one explicitly configured provider URL."""
    parsed = urllib.parse.urlsplit(endpoint)
    if (parsed.scheme not in {'http', 'https'} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError('Inference URL must be an HTTP(S) base URL without credentials or query')
    if parsed.scheme == 'http' and parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}:
        raise ValueError('Plain HTTP inference is permitted only for a local model endpoint')
    opener = urllib.request.build_opener(_NoRedirect)
    server = _UnixServer(str(socket_path), _Handler)
    observation_lock = threading.Lock()
    observed = False

    def forward(path, body):
        nonlocal observed
        try:
            request_body = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            raise OSError('Invalid inference JSON') from None
        try:
            validate_request(request_body, model)
        except (ValueError, TypeError):
            raise OSError('Inference request violates the text-only native-tool policy') from None
        if observe_first is not None:
            with observation_lock:
                if not observed:
                    observe_first(path, request_body)
                    observed = True
        request = urllib.request.Request(endpoint.rstrip('/') + path, data=body,
                                         headers={**headers, 'Content-Type': 'application/json'},
                                         method='POST')
        observation = response_telemetry.begin(path) if response_telemetry is not None else None
        try:
            response = opener.open(request, timeout=600)
        except urllib.error.HTTPError as error:
            response = error
        return response, observation

    server.forward = forward
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _inside(command: list[str]) -> int:
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 8765), _Handler)

    def forward(path, body):
        connection = _UnixConnection('/run/inference.sock')
        connection.request('POST', path, body=body,
                           headers={'Content-Type': 'application/json'})
        return connection.getresponse(), None

    server.forward = forward
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        return subprocess.call(command)
    finally:
        # All serving threads are daemon threads and the process is exiting.
        server.server_close()


def read_usage(events: Path) -> dict:
    """Keep the exec JSONL parser available to the native backend."""
    from .codex_telemetry import read_usage as parse_usage

    return parse_usage(events)


def request_skill_metadata(body):
    """Keep only skill names and locations from the initial developer messages."""
    from .exposure import prompt_skill_paths

    messages = body.get('input')
    if not isinstance(messages, list):
        return None
    texts = []
    for message in messages:
        if message.get('type') != 'message' or message.get('role') != 'developer':
            continue
        content = message['content']
        texts.extend([content] if isinstance(content, str) else (part['text'] for part in content))
    if not texts:
        return None
    skills = []
    for text in texts:
        if text.startswith('<skills_instructions>'):
            entries = prompt_skill_paths([text], Path('/workspace'))
            if not entries:
                return None
            skills.extend({'name': name, 'path': str(path) if path is not None else None}
                          for name, path in entries)
    return skills


def execute_trial(*, workspace: Path, prompt: str, profile: Path,
                  output: Path, settings: dict, developer_instructions: str | None = None) -> dict:
    """Execute a real trial. The caller creates workspace/profile and grades later.

    HARNESS_LAB_INFERENCE_URL is the provider's Responses API base URL.
    HARNESS_LAB_INFERENCE_API_KEY and HARNESS_LAB_INFERENCE_HEADERS (JSON) stay
    exclusively in the host relay; neither enters the sandbox or saved artifacts.
    """
    from .codex_telemetry import ResponseTelemetry

    setup_started = time.monotonic()
    output.mkdir(parents=True, exist_ok=True)
    if settings.get('profile', 'clean') != 'clean':
        raise ValueError('The endpoint runner requires the clean profile')
    if any(profile.iterdir()):
        raise ValueError('Each trial requires an empty, fresh profile')
    endpoint = os.environ.get('HARNESS_LAB_INFERENCE_URL')
    if not endpoint:
        raise ValueError('Set HARNESS_LAB_INFERENCE_URL to an authorized Responses API endpoint')
    if settings.get('inference_identity', {}).get('endpoint', endpoint) != endpoint:
        raise ValueError('Inference endpoint differs from the declared trial endpoint')
    headers = json.loads(os.environ.get('HARNESS_LAB_INFERENCE_HEADERS', '{}'))
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                               for k, v in headers.items()):
        raise ValueError('HARNESS_LAB_INFERENCE_HEADERS must be a JSON string mapping')
    if key := os.environ.get('HARNESS_LAB_INFERENCE_API_KEY'):
        headers['Authorization'] = f'Bearer {key}'
    binary = Path(shutil.which('codex') or '')
    if not binary.is_file():
        raise ValueError('Codex CLI is required')
    with binary.open('rb') as binary_file:
        binary_sha256 = hashlib.file_digest(binary_file, 'sha256').hexdigest()
    if settings.get('agent_binary_sha256') and settings['agent_binary_sha256'] != binary_sha256:
        raise ValueError('Installed Codex binary hash differs from the declared trial binary')
    version = subprocess.check_output([str(binary), '--version'], text=True).strip()
    expected = settings.get('agent_version')
    if expected and version.removeprefix('codex-cli ') != expected:
        raise ValueError(f'Installed {version} does not match requested Codex {expected}')
    (profile / '.codex').mkdir()
    codex = ['/opt/codex', 'exec', '--skip-git-repo-check', '--ignore-user-config',
             '--ephemeral', '--json', '--color', 'never',
             '--dangerously-bypass-approvals-and-sandbox',
             '-c', 'model_provider="harness_lab"',
             '-c', 'model_providers.harness_lab.name="Harness Lab inference relay"',
             '-c', 'model_providers.harness_lab.base_url="http://127.0.0.1:8765"',
             '-c', 'model_providers.harness_lab.wire_api="responses"',
             '-c', 'model_providers.harness_lab.requires_openai_auth=false',
             '-c', 'skills.bundled.enabled=false', '-c', 'web_search="disabled"',
             '--disable', 'multi_agent', '--disable', 'goals',
             '-c', 'check_for_update_on_startup=false',
             '-m', settings['model'], '-o', '/home/agent/agent-output.md', '-']
    if settings.get('reasoning_effort'):
        codex += ['-c', 'model_reasoning_effort=' + json.dumps(settings['reasoning_effort'])]
    if developer_instructions is not None:
        codex += ['-c', 'developer_instructions=' + json.dumps(developer_instructions, ensure_ascii=False)]
    events = output / 'events.jsonl'
    response_telemetry = ResponseTelemetry(MAX_BODY)
    prompt_skills = None
    request_observed = False

    def observe_first(path, body):
        nonlocal prompt_skills, request_observed
        if path == '/responses':
            prompt_skills = request_skill_metadata(body)
        request_observed = True

    with tempfile.TemporaryDirectory(prefix='harness-relay-') as temporary:
        socket_path = Path(temporary) / 'inference.sock'
        mounts = {'/opt/codex': binary, '/opt/execution.py': Path(__file__),
                  '/run/inference.sock': socket_path}
        command = sandbox_command(workspace=workspace, profile=profile, readonly_mounts=mounts)
        command += ['/usr/bin/python3', '/opt/execution.py', '--inside', *codex]
        with inference_relay(socket_path, endpoint, headers, settings['model'], observe_first=observe_first,
                             response_telemetry=response_telemetry), \
                events.open('wb') as stdout, \
                (output / 'stderr.log').open('wb') as stderr:
            started = time.monotonic()
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=stdout,
                                       stderr=stderr, start_new_session=True)
            try:
                process.communicate(prompt.encode(), timeout=settings.get('timeout_seconds', 600))
                stopped = time.monotonic()
                status = 'completed' if process.returncode == 0 else 'error'
            except subprocess.TimeoutExpired:
                stopped = time.monotonic()
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
                status = 'timeout'
    collect_agent_output(profile, output)
    result = {'status': status, 'exit_code': process.returncode, 'agent_seconds': stopped - started,
              'runner_setup_seconds': started - setup_started,
              **response_telemetry.merge(read_usage(events)),
              'profile': 'clean', 'isolation': 'verified' if request_observed else 'exploratory',
              'prompt_skills': prompt_skills,
              'provenance': {'backend': 'codex-bwrap-inference-relay',
                             'agent_version': version, 'agent_binary_sha256': binary_sha256,
                             'model': settings['model'],
                             'isolation': 'fresh filesystem, PID and network namespaces',
                             'inference_url': endpoint,
                             'usage_source': 'Responses API completion events',
                             'tool_calls_source': 'Codex exec JSONL tool events'}}
    (output / 'execution.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--inside', action='store_true')
    args, remainder = parser.parse_known_args()
    if not args.inside:
        parser.error('This entry point is used only by the isolated inference relay')
    sys.exit(_inside(remainder))
