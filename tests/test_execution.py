"""Boundary and transport checks. Fixture usage is never a benchmark result."""

import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from harness_lab.execution import (collect_agent_output, execute_trial, inference_relay,
                                   sandbox_command, validate_request, _UnixConnection)
from harness_lab.setup import apply_setup


class ExecutionTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('bwrap'), 'bubblewrap is required')
    def test_namespace_denies_host_files_network_and_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace, profile = root / 'workspace', root / 'profile'
            workspace.mkdir()
            profile.mkdir()
            marker = root / 'private'
            marker.write_text('must stay outside')
            probe = """
import os, pathlib, socket
assert 'HARNESS_PRIVATE_SENTINEL' not in os.environ
assert not pathlib.Path(%r).exists()
assert {name for _, name in socket.if_nameindex()} == {'lo'}
try:
    socket.create_connection(('1.1.1.1', 443), timeout=0.1)
except OSError:
    pass
else:
    raise AssertionError('external network available')
pathlib.Path('/workspace/proof').write_text('isolated')
""" % str(marker)
            with patch.dict(os.environ, {'HARNESS_PRIVATE_SENTINEL': 'private'}):
                subprocess.run(sandbox_command(workspace=workspace, profile=profile) +
                               ['/usr/bin/python3', '-c', probe], check=True)
            self.assertEqual((workspace / 'proof').read_text(), 'isolated')

    def test_relay_rejects_non_inference_path_and_wrong_model(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'relay.sock'
            with inference_relay(path, 'http://127.0.0.1:1/v1', {}, 'allowed'):
                for route, body, expected in [('/secrets', None, 403),
                                              ('/responses', {'model': 'wrong'}, 502)]:
                    connection = _UnixConnection(str(path))
                    connection.request('POST', route, body=json.dumps(body) if body is not None else b'')
                    response = connection.getresponse()
                    self.assertEqual(response.status, expected)
                    response.read()
                    connection.close()

    def test_output_collection_rejects_links_special_files_and_oversize(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile, output = root / 'profile', root / 'output'
            profile.mkdir()
            output.mkdir()
            secret = root / 'host-secret'
            secret.write_text('must not be copied')
            artifact = profile / 'agent-output.md'
            artifact.symlink_to(secret)
            with self.assertRaises(ValueError):
                collect_agent_output(profile, output)
            self.assertFalse((output / 'agent-output.md').exists())
            artifact.unlink()
            os.mkfifo(artifact)
            with self.assertRaises(ValueError):
                collect_agent_output(profile, output)
            artifact.unlink()
            with artifact.open('wb') as handle:
                handle.truncate(4 * 1024 * 1024 + 1)
            with self.assertRaises(ValueError):
                collect_agent_output(profile, output)
            artifact.write_text('ordinary final response')
            collect_agent_output(profile, output)
            self.assertEqual((output / artifact.name).read_text(), 'ordinary final response')

    def test_hosted_capabilities_and_remote_references_are_rejected(self):
        valid = {'model': 'allowed', 'store': False, 'input': [{'type': 'message',
                 'role': 'user', 'content': [{'type': 'input_text', 'text': 'Read https://example.com as text.'}]}],
                 'tools': [{'type': 'function', 'name': 'exec_command', 'parameters': {'type': 'object'}}]}
        validate_request(valid, 'allowed')
        attacks = [
            {'tools': [{'type': kind}]} for kind in
            ('web_search', 'web_search_preview', 'mcp', 'computer_use_preview', 'code_interpreter', 'file_search')
        ] + [
            {'previous_response_id': 'resp_private'}, {'conversation': 'conv_private'},
            {'input': [{'type': 'item_reference', 'id': 'private'}]},
            {'input': [{'type': 'message', 'role': 'user', 'content': [{'type': 'input_image', 'image_url': 'https://private/image'}]}]},
            {'input': [{'type': 'message', 'role': 'user', 'content': [{'type': 'input_file', 'file_id': 'private'}]}]},
            {'input': [{'type': 'function_call_output', 'call_id': 'x', 'output': [{'type': 'input_file', 'file_url': 'https://private/file'}]}]},
            {'tools': [{'type': 'function', 'name': 'shell', 'parameters': {'$ref': 'https://private/schema'}}]},
            {'tool_choice': {'type': 'web_search'}}, {'store': True},
        ]
        for attack in attacks:
            with self.subTest(attack=attack), self.assertRaises(ValueError):
                validate_request({**valid, **attack}, 'allowed')

    @unittest.skipUnless(shutil.which('codex'), 'CLI required')
    def test_binary_hash_mismatch_fails_before_inference(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'workspace').mkdir()
            (root / 'profile').mkdir()
            with patch.dict(os.environ, {'HARNESS_LAB_INFERENCE_URL': 'http://127.0.0.1:1/v1'}):
                with self.assertRaisesRegex(ValueError, 'binary hash differs'):
                    execute_trial(workspace=root / 'workspace', prompt='Do not run.',
                                  profile=root / 'profile', output=root / 'output',
                                  settings={'model': 'fixture-model', 'agent_binary_sha256': '0' * 64})

    @unittest.skipUnless(shutil.which('bwrap'), 'bubblewrap is required')
    def test_runtime_mount_masks_installed_benchmark_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace, profile, package = root / 'workspace', root / 'profile', root / 'package'
            workspace.mkdir()
            profile.mkdir()
            hidden = package / 'data/benchmarks'
            hidden.mkdir(parents=True)
            (hidden / 'reference-secret').write_text('oracle')
            (package / 'local_checks').mkdir()
            (package / 'local_checks/serving.py').write_text('private')
            cache = package / 'benchmark-cache'
            cache.mkdir()
            (cache / 'reference-secret').write_text('oracle')
            (package / 'execution.py').write_text('# runtime fixture')
            runtime_target = '/opt/harness-lab-runtime'
            with patch('harness_lab.execution.__file__', str(package / 'execution.py')), \
                    patch.dict(os.environ, HARNESS_LAB_CACHE=str(cache)):
                command = sandbox_command(workspace=workspace, profile=profile,
                                          readonly_mounts={runtime_target: package})
            subprocess.run(command + ['/usr/bin/python3', '-c',
                           f"from pathlib import Path; assert Path('{runtime_target}/execution.py').is_file(); "
                           f"assert not list(Path('{runtime_target}/data/benchmarks').iterdir()); "
                           f"assert not Path('{runtime_target}/benchmark-cache/reference-secret').exists(); "
                           f"assert not Path('{runtime_target}/local_checks/serving.py').exists()"],
                           check=True)

    @unittest.skipUnless(shutil.which('bwrap') and shutil.which('codex'), 'CLI and bubblewrap required')
    def test_real_codex_cli_passive_skill_and_project_guidance(self):
        requests = []

        class Fixture(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                item = {'type': 'message', 'id': 'msg_fixture', 'role': 'assistant',
                        'status': 'completed', 'content': [{'type': 'output_text',
                        'text': 'fixture response', 'annotations': []}]}
                if len(requests) == 1:
                    item = {'type': 'function_call', 'id': 'fc_fixture', 'call_id': 'call_fixture',
                            'name': 'exec_command', 'arguments': json.dumps({
                                'cmd': 'printf isolated > /workspace/fixture-proof',
                                'max_output_tokens': 1000, 'yield_time_ms': 1000})}
                items = [item]
                if len(requests) == 1:
                    items.extend(dict(item, id=f'fc_{i}', call_id=f'call_{i}',
                                      arguments=json.dumps({'cmd': 'true'})) for i in (2, 3))
                response_id = f'resp_{len(requests)}'
                events = [
                    {'type': 'response.created', 'response': {'id': response_id}},
                    *({'type': 'response.output_item.done', 'output_index': i, 'item': output}
                      for i, output in enumerate(items)),
                    {'type': 'response.completed', 'response': {'id': response_id,
                     'status': 'completed', 'output': items, 'usage': {
                         'input_tokens': 7, 'output_tokens': 3, 'total_tokens': 10,
                         'input_tokens_details': {'cached_tokens': 0}}}},
                ]
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                for event in events:
                    self.wfile.write(('data: ' + json.dumps(event) + '\n\n').encode())
                    self.wfile.flush()

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fixture)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                for name in ('workspace', 'profile', 'output'):
                    (root / name).mkdir()
                apply_setup(root / 'workspace', 'codex')
                with (root / 'workspace/AGENTS.md').open('a') as guidance:
                    guidance.write('\nPROJECT_AGENTS_MARKER\n')
                self.assertTrue((root / 'workspace/.codex/agents/staff-code-reviewer.toml').is_file())
                (root / 'host-home/.codex').mkdir(parents=True)
                skill = root / 'workspace/.agents/skills/trial-skill'
                skill.mkdir(parents=True)
                (skill / 'SKILL.md').write_text('---\nname: trial-skill\ndescription: Trial fixture skill.\n---\nCANDIDATE_SKILL_MARKER\n')
                ambient = root / 'host-home/.agents/skills/ambient'
                ambient.mkdir(parents=True)
                (ambient / 'SKILL.md').write_text('---\nname: ambient\ndescription: AMBIENT_SKILL_MARKER\n---\nAMBIENT_SKILL_MARKER\n')
                with patch.dict(os.environ, {
                    'HOME': str(root / 'host-home'),
                    'CODEX_HOME': str(root / 'host-home/.codex'),
                    'HARNESS_LAB_INFERENCE_URL': f'http://127.0.0.1:{server.server_port}',
                    'HARNESS_LAB_INFERENCE_HEADERS': '{}',
                    'HARNESS_LAB_INFERENCE_API_KEY': '',
                }):
                    result = execute_trial(workspace=root / 'workspace', prompt='Say fixture.',
                                           profile=root / 'profile', output=root / 'output',
                                           settings={'model': 'fixture-model', 'timeout_seconds': 30})
                self.assertEqual(result['status'], 'completed',
                                 (root / 'output/events.jsonl').read_text())
                self.assertEqual(len(result['provenance']['agent_binary_sha256']), 64)
                self.assertEqual(len(requests), 2)
                self.assertEqual(result['tool_calls'], 3)
                self.assertEqual(result['agent_turns'], 2)
                self.assertEqual(result['input_tokens'], 14)
                self.assertEqual(result['output_tokens'], 6)
                self.assertEqual((root / 'workspace/fixture-proof').read_text(), 'isolated')
                self.assertEqual((root / 'output/agent-output.md').read_text().strip(), 'fixture response')
                self.assertEqual(requests[0]['model'], 'fixture-model')
                self.assertEqual(result['profile'], 'clean')
                self.assertEqual(result['isolation'], 'verified')
                self.assertIn({'name': 'trial-skill', 'path': '/workspace/.agents/skills/trial-skill/SKILL.md'},
                              result['prompt_skills'])
                self.assertNotIn('CANDIDATE_SKILL_MARKER', json.dumps(result))
                self.assertIn('trial-skill', json.dumps(requests))
                self.assertIn('Trial fixture skill.', json.dumps(requests))
                self.assertNotIn('CANDIDATE_SKILL_MARKER', json.dumps(requests))
                self.assertIn('PROJECT_AGENTS_MARKER', json.dumps(requests))
                self.assertNotIn('staff-code-reviewer', json.dumps(requests))
                self.assertNotIn('multi_agent_v1', [tool['name'] for tool in requests[0]['tools']])
                self.assertNotIn('AMBIENT_SKILL_MARKER', json.dumps(requests))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
