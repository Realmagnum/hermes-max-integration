"""P2: typed child target grammar uses minimum Core's public parser hook."""
import importlib.util
import json
from types import SimpleNamespace

import pytest

from tests.test_host_bridge_repair2 import bridge_module, harness_env


@pytest.mark.parametrize('target,query', [
    ('chat:-42', {'chat_id': '-42'}),
    ('chat:42', {'chat_id': '42'}),
    ('user:42', {'user_id': '42'}),
    ('42', {'user_id': '42'}),
])
@pytest.mark.parametrize('allowed', [True, False])
def test_scoped_destination_through_core_cli(target, query, allowed, tmp_path, monkeypatch, capsys):
    import sys

    harness, log, _ = harness_env(tmp_path, monkeypatch)
    monkeypatch.setenv('MAX_PROBE_ALLOWED_TARGETS', target if allowed else 'other-target')
    bridge = bridge_module()
    monkeypatch.setattr(bridge, 'hermes_command', lambda args: [sys.executable, str(harness), *args])
    body = {'attachments': [{'type': 'sticker', 'payload': {'code': 'fixture'}}]}
    path = tmp_path / 'body.json'
    path.write_text(json.dumps(body))
    with pytest.raises(SystemExit) as exc:
        bridge.run_cli(SimpleNamespace(to=f'max:{target}', body_file=str(path)))
    output = capsys.readouterr()
    assert exc.value.code == (0 if allowed else 1), output
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert any('policy_snapshot' in event for event in events), events
    requests = [event for event in events if 'http' in event]
    if allowed:
        message, = requests
        assert message['query'] == query
        assert message['body'] == body
    else:
        assert not requests, events


@pytest.mark.parametrize('target', [
    '', 'chat:', 'user:', 'chat:+42', 'chat:42:7', 'chat:--42',
    'room:42', 'user:abc', 'chat:１２', 'chat:123456789012345678901',
])
def test_scoped_parser_rejects_invalid_grammar(target, tmp_path, monkeypatch):
    bridge = bridge_module()
    path = tmp_path / 'envelope.txt'
    path.write_text(bridge.encode_body({'attachments': [{'type': 'sticker', 'payload': {'code': 'fixture'}}]}))
    monkeypatch.setenv(bridge.OPT_IN, str(path))
    options = bridge.registration_options()
    assert 'target_ref_syntax_fn' not in options
    with pytest.raises(ValueError):
        options['parse_target_ref_fn'](target)

    if importlib.util.find_spec('gateway.outbound') is not None:
        from gateway.outbound.targets import resolve_send_target
    else:
        from tools.send_message_tool import resolve_send_target

    from gateway.platform_registry import platform_registry
    from hermes_cli.plugins import PluginContext, PluginManager, PluginManifest

    import adapter

    # Real registration/resolution: invalid grammar is an error, not directory
    # fallback, even when Core's caller requests unresolved references.
    monkeypatch.setattr(platform_registry, '_entries', dict(platform_registry._entries))
    adapter.register(PluginContext(PluginManifest(name='max-platform', kind='platform', source='user'), PluginManager()))
    chat_id, thread_id, error = resolve_send_target('max', target, pass_unresolved_references=True)
    assert chat_id is None and thread_id is None and error


def test_parser_registration_is_scoped_to_protocol_file(tmp_path, monkeypatch):
    bridge = bridge_module()
    monkeypatch.delenv(bridge.OPT_IN, raising=False)
    assert bridge.registration_options() == {}
    path = tmp_path / 'plain.txt'
    path.write_text('ordinary message')
    monkeypatch.setenv(bridge.OPT_IN, str(path))
    assert bridge.registration_options() == {}
