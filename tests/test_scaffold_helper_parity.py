"""Offline parity contracts for project and manifest-backed plugin scaffolds."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import textwrap
import warnings

import pytest

from easycord import cli, plugin_creator as creator

# Frozen before consolidation at f39b827: every emitted path and raw template byte.
_GOLDEN_FILES = {
    "project:greetings:minimal": "c2ee59b04a87894566c44434b032193533d3decd7fe740cb244861f1d9fd129d",
    "project:greetings:plugin": "52777e879c1f277176eea54bf6208c947b9e8cbc37cc4e71f2178281eab22a0b",
    "project:greetings:community": "2f0ecd0e58427569b2253b7faa03950b75ccf2ec749eb65d2c896518489eb9aa",
    "project:greetings:ai": "59d85c5bbc23e80d497b85221f3708059bf44639d1255b488541d23ef07c6a79",
    "project:greetings:database": "d8406e045d656206a20a2df74bbdc4894870e5656aae0bb715a8bb589068fad4",
    "plugin:greetings:in-project": "8b0534f999a4195288d1d8b19f6fe53c1c6279ebf3a1e314df7434bf944dbf85",
    "plugin:greetings:package": "57dbb306a32df19ca9f9912adbbde77453769b2d3c9893c2d03a83306e08eec1",
    "project:class:minimal": "781b37a260ad12ab07fb9a8ce0ba0999c496da9d6fe25033b5c4c298c680d882",
    "project:class:plugin": "a208e39ae4b7afde349377605ba86bf3c0ed2ca94a899b299934f9c84c0df3c1",
    "project:class:community": "a9e9fe8b9a2527c71af45b4b37a5c239804c61e948b8c0362f47a7669ea44f72",
    "project:class:ai": "86ee899f28ebc17a950aec8ca9b5c79ac8225668e316db7342d6c489e9770f0f",
    "project:class:database": "f7bf3192852b0a38160f9d198b69347b99879d269d502bacbcec1a2f9c6860c3",
    "plugin:class:in-project": "235cc45024a9c6ab26f24fbb7eac3802e204254f888f68cbb01e508a573a44ef",
    "plugin:class:package": "9b891204c0a64cde489fe831e01b016e2e6ed1d5d284b3f589c63047d3020041",
    "project:123 test:minimal": "65645742c8c608ee89decf6de1f1d377fd59ee1610096f00b2d4a212191e9bee",
    "project:123 test:plugin": "d693c1b42c8a0c6c86e54007a9e22ef2ba72176afd0ad45152d0bdb46c56fd25",
    "project:123 test:community": "276d9e66b8a397f3068f548b17d0e27b88c55deef825a4dc251e6d9eb033d8a9",
    "project:123 test:ai": "f9aaefb03948f189241e071fa1c24e8666aa30f95f8c445ef116dff426a974dc",
    "project:123 test:database": "2497541362b8b742c19176da27e32dc71046bdd89671db8f7b9527dbad502bfc",
    "plugin:123 test:in-project": "523fc2481c5a2f053c0cd43f77807c16120f4b118ffb8813ef3da0291a48a15e",
    "plugin:123 test:package": "aa92a85c8b27b766bdfef4b8fb01c7d181040deca82e2acff4401c4a88ddc140",
    "project:ReadyPlugin:minimal": "50b5c34a73ef04daf7ffc2e6fea33feaba7f65b3f149f418ebccba65a28b2d4a",
    "project:ReadyPlugin:plugin": "8815ec71e287f695870645edfe782c047c75a5036fba0d1cce06fa05042f0e32",
    "project:ReadyPlugin:community": "469669bf8040d6bd14ac857ae48c58a46e1196178330428ee86b3f9c9f8ef482",
    "project:ReadyPlugin:ai": "2e505851d7bee26c1c18c9069bef5a1b28adf86d1d9b4534ea0f0b40004e5fe9",
    "project:ReadyPlugin:database": "759e75248a0ffc51df6b4dd8961a3af1070f96b8055fcc23d5a5fab500440f8f",
    "plugin:ReadyPlugin:in-project": "c42f93dd061fc35365fe63274aedd91d8ca39bc90169c1bf9167c4749da05f07",
    "plugin:ReadyPlugin:package": "0e9786fc4ce27117031d5943254d91748490444838ed54ce14a48d5870940e9e"
}


@pytest.mark.parametrize("case, expected", _GOLDEN_FILES.items())
def test_scaffold_contents_and_written_order_match_baseline(tmp_path, case, expected):
    kind, name, mode = case.split(":")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        if kind == "project":
            files = cli._project_files(name, mode)
            written = cli._write_new_project(tmp_path, name, template=mode)
        else:
            options = creator.PluginScaffoldOptions(name=name, target=tmp_path, mode=mode)
            make_files = creator._in_project_files if mode == "in-project" else creator._package_files
            files, manifest = make_files(options)
            result = creator.create_plugin_scaffold(options)
            assert result.manifest == manifest
            assert result.target == tmp_path
            written = result.written
    assert hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest() == expected
    assert written == [tmp_path / relative for relative in files]
    assert {str(path.relative_to(tmp_path)): path.read_text(encoding="utf-8") for path in written} == {
        relative: textwrap.dedent(content) for relative, content in files.items()
    }


@pytest.mark.parametrize("name, module, class_base", [
    ("", "plugin", "Plugin"), ("!!!", "plugin", "Plugin"),
    ("my cool bot", "my_cool_bot", "MyCoolBot"),
    ("123 bot", "plugin_123_bot", "Plugin123Bot"),
    ("class", "class", "Class"), ("ReadyPlugin", "readyplugin", "ReadyPlugin"),
])
def test_shared_names_preserve_caller_specific_policies(name, module, class_base):
    assert creator.module_name(name) == module
    assert creator.package_name(name) == module.replace("_", "-")
    assert cli._module_name(name) == ("plugin_class" if name == "class" else module)
    assert cli._class_name(name) == class_base
    assert creator.class_name(name, suffix="") == class_base
    assert creator.class_name(name) == (class_base if class_base.endswith("Plugin") else class_base + "Plugin")
    assert cli._starter_plugin_class(name, "plugin") == class_base + "Plugin"


@pytest.mark.parametrize("name, expected", [
    ("test bot", "bot_test_bot"), ("my test", "my_test_plugin"),
    ("1 test", "plugin_1_test_plugin"), ("test test", "bot_test_test_plugin"),
])
def test_project_collection_warning_still_points_at_caller(name, expected):
    with pytest.warns(UserWarning) as caught:
        assert cli._module_name(name) == expected
    warning = caught[0]
    assert warning.filename == __file__
    assert str(warning.message) == (
        f"Project name {name!r} maps to module {creator.module_name(name)!r}, which pytest "
        f"would collect as a test file; renamed to {expected!r}."
    )


def _scaffold_case(target, kind):
    if kind == "project":
        return cli._project_files("greetings", "plugin"), lambda: cli._write_new_project(target, "greetings"), SystemExit
    options = creator.PluginScaffoldOptions(name="greetings", target=target, mode=kind)
    make_files = creator._in_project_files if kind == "in-project" else creator._package_files
    return make_files(options)[0], lambda: creator.create_plugin_scaffold(options), FileExistsError


@pytest.mark.parametrize("kind", ["project", "in-project", "package"])
def test_existing_file_failure_preserves_partial_write_timing(tmp_path, kind):
    files, create, error = _scaffold_case(tmp_path, kind)
    before, blocked, *after = files
    collision = tmp_path / blocked
    collision.parent.mkdir(parents=True, exist_ok=True)
    collision.write_text("keep existing contents", encoding="utf-8")
    with pytest.raises(error) as caught:
        create()
    assert str(caught.value) == f"Refusing to overwrite existing file: {collision}"
    assert collision.read_text(encoding="utf-8") == "keep existing contents"
    assert (tmp_path / before).read_text(encoding="utf-8") == textwrap.dedent(files[before])
    assert all(not (tmp_path / relative).exists() for relative in after)


@pytest.mark.parametrize("mode", ["in-project", "package"])
def test_plugin_overwrite_remains_explicit(tmp_path, mode):
    options = creator.PluginScaffoldOptions(name="greetings", target=tmp_path, mode=mode)
    first = creator.create_plugin_scaffold(options)
    original = {path: path.read_bytes() for path in first.written}
    first.plugin_path.write_text("user edits", encoding="utf-8")
    with pytest.raises(FileExistsError):
        creator.create_plugin_scaffold(options)
    assert first.plugin_path.read_text(encoding="utf-8") == "user edits"
    options.overwrite = True
    replacement = creator.create_plugin_scaffold(options)
    assert replacement.written == first.written
    assert {path: path.read_bytes() for path in replacement.written} == original


@pytest.mark.parametrize("kind", ["project", "plugin"])
def test_unknown_mode_fails_without_creating_target(tmp_path, kind):
    target = tmp_path / "missing"
    if kind == "project":
        with pytest.raises(SystemExit, match="^Unknown project template: unknown$"):
            cli._write_new_project(target, "greetings", template="unknown")
    else:
        with pytest.raises(ValueError, match="^Unknown plugin scaffold mode: 'unknown'$"):
            creator.create_plugin_scaffold(creator.PluginScaffoldOptions(name="greetings", target=target, mode="unknown"))
    assert not target.exists()
