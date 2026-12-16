"""VOX-001 — Core picks the auto-TTS container from the platform entry: only platforms
declaring ``opus_voice`` get a ``.ogg`` path with guaranteed Ogg/Opus bytes. Without the
trait a WAV-emitting TTS provider lands as wav bytes inside a ``.mp3`` name, and MAX shows
the delivered file as mp3. These tests pin the declaration and its version-probe gating."""

import sys
from dataclasses import dataclass

import adapter as A


def _patch_entry(monkeypatch, entry_cls):
    module = type(sys)("gateway.platform_registry")
    module.PlatformEntry = entry_cls
    monkeypatch.setitem(sys.modules, "gateway.platform_registry", module)


def test_probe_true_when_entry_has_the_field(monkeypatch):
    @dataclass
    class EntryWithField:
        name: str = ""
        opus_voice: bool = False

    _patch_entry(monkeypatch, EntryWithField)
    assert A._core_accepts_kwarg("opus_voice") is True
    assert A._core_accepts_kwarg("no_such_kwarg") is False


def test_probe_false_when_entry_lacks_the_field(monkeypatch):
    @dataclass
    class EntryWithoutField:
        name: str = ""

    _patch_entry(monkeypatch, EntryWithoutField)
    assert A._core_accepts_kwarg("opus_voice") is False


def test_probe_false_when_registry_unimportable(monkeypatch):
    monkeypatch.setitem(sys.modules, "gateway.platform_registry", None)
    assert A._core_accepts_kwarg("opus_voice") is False


def test_entry_extra_matches_this_core():
    from gateway.platform_registry import PlatformEntry

    supported = "opus_voice" in getattr(PlatformEntry, "__dataclass_fields__", {})
    assert A._PLATFORM_ENTRY_EXTRA.get("opus_voice") is (True if supported else None)


def test_register_declares_the_trait(monkeypatch):
    captured: dict = {}

    class _Ctx:
        def register_platform(self, **kwargs):
            captured.update(kwargs)

        def register_tool(self, **kwargs):
            return None

        def register_hook(self, *_args, **_kwargs):
            return None

        def register_skill(self, *_args, **_kwargs):
            return None

        def register_cli_command(self, **_kwargs):
            return None

    A.register(_Ctx())
    if A._core_accepts_kwarg("opus_voice"):
        assert captured.get("opus_voice") is True
    else:  # pragma: no cover — exercised only on a Core predating the trait
        assert "opus_voice" not in captured
