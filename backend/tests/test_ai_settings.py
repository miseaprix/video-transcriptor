"""AI connections: address rules, API key protection, connection test."""

from __future__ import annotations

import asyncio
import json
import logging
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import build_session_factory, create_db_engine, session_scope
from app.main import create_app
from app.models import AppSetting
from app.services.ai import network
from app.services.ai.client import Connection, ModelClient
from app.services.ai.errors import AiError, ContextExceeded
from app.services.ai.network import classify, normalise_base_url, origin_of
from app.services.ai.settings import MODES
from fake_model import Call, FakeModelServer, Reply

KEY = "sk-secret-123456"  # gitleaks:allow (fausse clé de test)


def connection(url: str, **values: object) -> dict:
    return {"base_url": url, "model": "petit:latest", **values}


def create(client: TestClient, name: str, url: str, **values: object) -> dict:
    """The profile just created."""
    response = client.post("/api/ai/profiles", json={"name": name, **connection(url, **values)})
    assert response.status_code == 201, response.text
    return response.json()["profiles"][-1]


def update(client: TestClient, profile: dict, url: str, **values: object):
    body = {"name": profile["name"], **connection(url, **values)}
    return client.put(f"/api/ai/profiles/{profile['id']}", json=body)


def activate(client: TestClient, profile: dict, **values: object):
    return client.post(f"/api/ai/profiles/{profile['id']}/activate", json=values)


def settings_of(client: TestClient) -> dict:
    return client.get("/api/ai/settings").json()


def mode_choice(profile: str | None = None, **values: object) -> dict:
    empty = {"model": None, "context_tokens": None, "own_sources": False}
    return {"profile": profile, **empty, **values}


def profiles_of_modes(settings: dict) -> list[str | None]:
    return [settings["modes"][mode]["profile"] for mode in ("summary", "actions", "chat")]


def secrets_file(app) -> Path:
    return app.state.settings.data_dir / "ai-secrets.json"


def fake_dns(monkeypatch: pytest.MonkeyPatch, names: dict[str, str]) -> None:
    """Resolve the given names to a chosen address."""
    real = network.resolve

    async def resolve(url: str):
        host = network.host_of(url)
        if host in names and classify(names[host]) == "forbidden":
            return await real(f"http://{names[host]}")
        if host in names:
            return network.Target((names[host],), classify(names[host]))
        return await real(url)

    monkeypatch.setattr("app.services.ai.client.resolve", resolve)
    monkeypatch.setattr("app.services.ai.settings.resolve", resolve)


def test_addresses() -> None:
    assert classify("127.0.0.1") == classify("::1") == classify("::ffff:127.0.0.1") == "machine"
    assert classify("192.168.1.4") == classify("100.100.1.1") == classify("fd12::1") == "network"
    assert classify("8.8.8.8") == classify("2606:4700::1111") == "external"
    for address in ("169.254.169.254", "fe80::1%en0", "0.0.0.0", "224.0.0.1", "fd00:ec2::254"):
        assert classify(address) == "forbidden"


def test_urls_are_normalised() -> None:
    assert normalise_base_url(" http://Nas:11434/ ", "ollama") == "http://nas:11434"
    assert normalise_base_url("http://nas:11434/v1", "ollama") == "http://nas:11434"
    assert normalise_base_url("http://nas/ollama/api/", "ollama") == "http://nas:80/ollama"
    assert normalise_base_url("https://api.exemple.fr", "openai") == "https://api.exemple.fr:443/v1"
    assert normalise_base_url("http://[::1]:8080/v1/chat/completions", "openai") == (
        "http://[::1]:8080/v1"
    )
    assert origin_of("https://a.fr/x") != origin_of("http://a.fr/x")
    for url in (
        "ftp://nas",
        "file:///etc/passwd",
        "nas:11434",
        "http://",
        "http://u:p@nas",
        "http://nas?x=1",
        "http://nas#x",
        "http://nas:99999",
    ):
        with pytest.raises(AiError):
            normalise_base_url(url, "ollama")


def test_key_is_never_returned_nor_logged(app_client, model_server, capsys, caplog) -> None:
    client, app = app_client
    logging.getLogger().setLevel("DEBUG")
    model_server.required_key = KEY
    profile = create(client, "Maison", model_server.url, api_key=KEY)
    assert profile["key_saved"] is True

    path = secrets_file(app)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    copied = client.post(f"/api/ai/profiles/{profile['id']}/duplicate", json={})
    copy = copied.json()["profiles"][1]
    assert copy["key_saved"] is True
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    database = b"".join(item.read_bytes() for item in path.parent.glob("test.db*"))
    assert KEY.encode() not in database

    # The test of a saved profile uses its key; an unsaved one has none.
    for identifier in (profile["id"], copy["id"]):
        body = connection(model_server.url, profile=identifier)
        tested = client.post("/api/ai/test", json=body)
        assert tested.status_code == 200, tested.text
        assert model_server.calls[-1].headers["authorization"] == f"Bearer {KEY}"
    unsaved = client.post("/api/ai/test", json=connection(model_server.url))
    assert unsaved.json()["error"]["code"] == "ai_unauthorized"

    # A body refused by validation must not be echoed.
    refused = client.post("/api/ai/profiles", json={"base_url": 3, "api_key": KEY, "name": [KEY]})
    assert refused.status_code == 422
    bad_key = update(client, profile, model_server.url, api_key=KEY + "\né")
    assert bad_key.status_code == 422

    everything = "".join(
        [
            *(item.text for item in (copied, tested, unsaved, refused, bad_key)),
            activate(client, copy).text,
            client.get("/api/ai/settings").text,
            client.get("/api/config").text,
            client.delete(f"/api/ai/profiles/{profile['id']}").text,
            capsys.readouterr().out,
            caplog.text,
        ]
    )
    assert "Paramétrage IA activé" in everything
    assert KEY not in everything


def test_loose_permissions_are_tightened(app_client, model_server) -> None:
    client, app = app_client
    create(client, "Maison", model_server.url, api_key=KEY)
    secrets_file(app).chmod(0o644)
    assert settings_of(client)["profiles"][0]["key_saved"] is True
    assert stat.S_IMODE(secrets_file(app).stat().st_mode) == 0o600


def test_key_does_not_follow_a_change_of_host(app_client, model_server) -> None:
    client, app = app_client
    other = FakeModelServer()
    try:
        profile = create(client, "Maison", model_server.url, api_key=KEY)
        moved = connection(other.url, profile=profile["id"])
        # Neither a test nor a save may hand the key over to the new address.
        assert client.post("/api/ai/test", json=moved).status_code == 200
        saved = update(client, profile, other.url).json()
        assert saved["profiles"][0]["key_saved"] is False
        assert saved["key_dropped"] is True
        client.post("/api/ai/test", json=moved)
        assert other.calls and all("authorization" not in call.headers for call in other.calls)
        # Coming back does not revive the old key either.
        back = update(client, profile, model_server.url).json()
        assert back["profiles"][0]["key_saved"] is False
        assert not secrets_file(app).exists()
    finally:
        other.close()


def test_same_host_keeps_the_key_until_cleared(app_client, model_server) -> None:
    client, _app = app_client
    profile = create(client, "Maison", model_server.url, api_key=KEY)
    kept = update(client, profile, model_server.url + "/", model="grand:12b").json()
    assert kept["profiles"][0]["key_saved"] is True
    assert kept["profiles"][0]["model"] == "grand:12b"
    cleared = update(client, profile, model_server.url, clear_api_key=True).json()
    assert cleared["profiles"][0]["key_saved"] is False
    assert cleared["key_dropped"] is False


# ----------------------------------------------------------------------
# Profiles
# ----------------------------------------------------------------------
def test_one_active_profile_serves_the_three_modes(app_client, model_server) -> None:
    client, app = app_client
    store = app.state.ai_settings
    assert settings_of(client) == {
        "configured": False,
        "active": None,
        "profiles": [],
        "modes": {mode: mode_choice() for mode in MODES},
        "key_dropped": False,
        "modes_reset": [],
    }
    first = create(client, "Maison", model_server.url, api_key=KEY, keep_alive_seconds=300)
    second = create(
        client, "Rapide", model_server.url, provider="openai", model="autre", api_key="cle-2",
        context_tokens=8192,
    )
    assert settings_of(client)["active"] == first["id"]  # the first one, not the latest
    for mode in MODES:
        used = store.connection_for(mode)
        assert (used.model, used.api_key, used.keep_alive_seconds) == ("petit:latest", KEY, 300)
    assert KEY not in repr(used)

    assert activate(client, second).json()["active"] == second["id"]
    for mode in MODES:
        used = store.connection_for(mode)
        assert (used.provider, used.model, used.api_key) == ("openai", "autre", "cle-2")
        assert (used.context_tokens, used.keep_alive_seconds) == (8192, 60)
    # Back in one step: nothing has to be typed again.
    activate(client, first)
    assert store.connection_for("chat").api_key == KEY
    assert activate(client, {"id": "absent"}).status_code == 404


def test_names_tell_profiles_apart(app_client, model_server) -> None:
    client, _app = app_client
    profile = create(client, "  Maison   bis ", model_server.url)
    assert profile["name"] == "Maison bis"
    for name, code in (("maison BIS", 409), ("  ", 422), ("x" * 81, 422)):
        body = {"name": name, **connection(model_server.url)}
        assert client.post("/api/ai/profiles", json=body).status_code == code
    assert update(client, profile, model_server.url).status_code == 200  # its own name
    for _time in range(2):
        client.post(f"/api/ai/profiles/{profile['id']}/duplicate", json={})
    settings = settings_of(client)
    assert {item["name"] for item in settings["profiles"]} == {
        "Maison bis",
        "Maison bis (copie)",
        "Maison bis (copie 2)",
    }
    assert settings["active"] == profile["id"]


def test_deleting_a_profile_erases_its_key(app_client, model_server) -> None:
    client, app = app_client
    first = create(client, "Maison", model_server.url, api_key=KEY)
    second = create(client, "Rapide", model_server.url, api_key="cle-2")
    client.put("/api/ai/modes/chat", json={"profile": second["id"]})

    refused = client.delete(f"/api/ai/profiles/{first['id']}")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "ai_profile_active"
    assert KEY in secrets_file(app).read_text()

    left = client.delete(f"/api/ai/profiles/{second['id']}").json()
    assert [item["id"] for item in left["profiles"]] == [first["id"]]
    assert left["modes"]["chat"] == mode_choice()  # follows the active profile again
    assert "cle-2" not in secrets_file(app).read_text()
    assert app.state.ai_settings.connection_for("chat").api_key == KEY

    # The last one can go, even though it is active.
    assert client.delete(f"/api/ai/profiles/{first['id']}").json()["configured"] is False
    assert not secrets_file(app).exists()
    assert client.get("/api/config").json()["ai"]["configured"] is False
    assert client.delete(f"/api/ai/profiles/{first['id']}").status_code == 404


def test_a_mode_can_keep_its_own_profile(app_client, model_server) -> None:
    client, app = app_client
    first = create(client, "Maison", model_server.url)
    second = create(client, "Rapide", model_server.url, model="grand:12b")
    third = create(client, "Autre", model_server.url, model="autre")
    store = app.state.ai_settings

    def models() -> list[str]:
        return [store.connection_for(mode).model for mode in MODES]

    assigned = client.put("/api/ai/modes/chat", json={"profile": second["id"]})
    assert profiles_of_modes(assigned.json()) == [None, None, second["id"]]
    assert models() == ["petit:latest", "petit:latest", "grand:12b"]
    activate(client, third)
    assert models() == ["autre", "autre", "grand:12b"]
    client.put("/api/ai/modes/chat", json={"profile": None})
    assert models() == ["autre"] * 3
    assert client.put("/api/ai/modes/chat", json={"profile": "absent"}).status_code == 404
    assert client.put("/api/ai/modes/autre", json={"profile": first["id"]}).status_code == 422


def test_a_mode_can_use_another_model_of_the_same_server(app_client, model_server) -> None:
    client, app = app_client
    home = create(client, "Maison", model_server.url, api_key=KEY, keep_alive_seconds=300)
    store = app.state.ai_settings
    choice = mode_choice(home["id"], model="grand:12b", context_tokens=32_768)
    saved = client.put("/api/ai/modes/summary", json=choice)
    assert saved.json()["modes"]["summary"] == choice
    used = store.connection_for("summary")
    assert (used.model, used.context_tokens, used.api_key) == ("grand:12b", 32_768, KEY)
    assert (used.keep_alive_seconds, used.own_sources) == (300, False)
    assert store.connection_for("actions").model == "petit:latest"

    for body, code in (
        (mode_choice(model="grand:12b", context_tokens=8192), "ai_profile_required"),
        (mode_choice(home["id"], model="grand:12b"), "ai_context_required"),
        (mode_choice(home["id"], context_tokens=8192), "ai_context_required"),
        (mode_choice(home["id"], own_sources=True), "ai_chat_only"),
    ):
        refused = client.put("/api/ai/modes/summary", json=body)
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, code)
    assert settings_of(client)["modes"]["summary"] == choice

    # Same server, other model for the profile: the choice of the mode still makes sense.
    kept = update(client, home, model_server.url, model="autre").json()
    assert (kept["modes"]["summary"], kept["modes_reset"]) == (choice, [])


def test_own_sources_are_allowed_to_one_model_of_the_chat(app_client, model_server) -> None:
    client, app = app_client
    home = create(client, "Maison", model_server.url)
    store = app.state.ai_settings
    refused = client.put("/api/ai/modes/chat", json=mode_choice(own_sources=True))
    assert refused.json()["error"]["code"] == "ai_profile_required"

    allowed = mode_choice(home["id"], own_sources=True)
    client.put("/api/ai/modes/chat", json=allowed)
    assert [store.connection_for(mode).own_sources for mode in MODES] == [
        mode == "chat" for mode in MODES
    ]
    # A new key or context is still the same model; another model or server is not.
    same = update(client, home, model_server.url, context_tokens=8192).json()
    assert same["modes"]["chat"] == allowed
    for url, model in ((model_server.url, "grand:12b"), ("http://127.0.0.1:9", "grand:12b")):
        client.put("/api/ai/modes/chat", json=allowed)
        changed = update(client, home, url, model=model).json()
        assert changed["modes"]["chat"] == mode_choice(home["id"])
        assert changed["modes_reset"] == ["chat"]
        assert store.connection_for("chat").own_sources is False


def test_privacy_names_every_host_and_the_one_with_its_own_sources(app_client, monkeypatch) -> None:
    client, _app = app_client
    names = {"nas.maison": "192.168.1.9", "docs.maison": "192.168.1.10"}
    fake_dns(monkeypatch, names)
    create(client, "Maison", "http://nas.maison:11434")
    gateway = create(client, "Documents", "http://docs.maison:8000", provider="openai")

    def privacy(**choice: object) -> tuple:
        assert client.put("/api/ai/modes/chat", json=choice).status_code == 200
        config = client.get("/api/config").json()
        assert config["ai"]["locality"] == "network" and config["ai"]["outside_hosts"] == []
        return config["ai"]["hosts"], config["ai"]["relay_host"], config["local_only"]

    both = ["docs.maison", "nas.maison"]
    assert privacy(profile=gateway["id"]) == (both, None, True)
    assert privacy(profile=gateway["id"], own_sources=True) == (both, "docs.maison", False)
    assert privacy(profile=None) == (["nas.maison"], None, True)


def test_first_form_of_the_modes_is_still_read(app_client, model_server) -> None:
    client, app = app_client
    create(client, "Maison", model_server.url)
    fast = create(client, "Rapide", model_server.url, model="grand:12b")
    with session_scope(app.state.session_factory) as db:
        row = db.get(AppSetting, "ai_profiles")
        row.value = {**row.value, "modes": {"summary": None, "actions": None, "chat": fast["id"]}}
    assert profiles_of_modes(settings_of(client)) == [None, None, fast["id"]]
    assert app.state.ai_settings.connection_for("chat").model == "grand:12b"


def test_external_service_needs_a_confirmation(app_client, monkeypatch) -> None:
    client, app = app_client
    assert client.get("/api/config").json()["ai"]["locality"] == "machine"
    names = {"api.exemple.fr": "93.184.216.34", "nas.maison": "192.168.1.9"}
    fake_dns(monkeypatch, names)
    home = create(client, "Maison", "http://nas.maison:11434")
    body = {"name": "Nuage", **connection("https://api.exemple.fr", provider="openai")}
    refused = client.post("/api/ai/profiles", json=body)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "ai_external_confirmation"
    cloud = create(
        client, "Nuage", "https://api.exemple.fr", provider="openai", confirm_external=True
    )
    assert cloud["locality"] == "external"

    def ai() -> dict:
        config = client.get("/api/config").json()
        assert config["local_only"] is (config["ai"]["locality"] != "external")
        assert client.get("/api/system").json()["local_only"] is config["local_only"]
        return config["ai"]

    # Saved, but not used: the interface still says that everything stays at home.
    home_only = {
        "configured": True,
        "locality": "network",
        "hosts": ["nas.maison"],
        "outside_hosts": [],
        "relay_host": None,
    }
    cloud_used = {
        **home_only,
        "locality": "external",
        "hosts": ["api.exemple.fr"],
        "outside_hosts": ["api.exemple.fr"],
    }
    assert ai() == home_only
    refused = activate(client, cloud)
    assert refused.json()["error"]["code"] == "ai_external_confirmation"
    assert settings_of(client)["active"] == home["id"]
    assert ai() == home_only

    assert activate(client, cloud, confirm_external=True).status_code == 200
    assert ai() == cloud_used
    activate(client, home)
    assert ai() == home_only

    # One mode is enough to send text outside.
    assert client.put("/api/ai/modes/chat", json={"profile": cloud["id"]}).status_code == 409
    choice = {"profile": cloud["id"], "confirm_external": True}
    assert client.put("/api/ai/modes/chat", json=choice).status_code == 200
    assert ai() == {**cloud_used, "hosts": ["api.exemple.fr", "nas.maison"]}
    client.put("/api/ai/modes/chat", json={"profile": None})

    # A private name which became public since it was saved is noticed when activating.
    moved = create(client, "Mobile", "http://nas.maison:11435")
    names["nas.maison"] = "93.184.216.35"
    assert activate(client, moved).json()["error"]["code"] == "ai_external_confirmation"
    names["nas.maison"] = "169.254.169.254"
    forbidden = activate(client, moved, confirm_external=True)
    assert forbidden.json()["error"]["code"] == "ai_forbidden_address"
    assert app.state.ai_settings.public().active == home["id"]


def test_started_generation_keeps_its_profile(ai) -> None:
    """Both the running generation and the one waiting behind it."""
    other = FakeModelServer()
    try:
        first = settings_of(ai.client)["profiles"][0]
        second = create(ai.client, "Rapide", other.url, model="grand:12b")
        ai.server.reply = lambda _call: Reply("{}", delay=0.4)
        ai.post("/summary")
        ai.wait(lambda: ai.server.generations)
        queued = ai.post("/actions").json()
        assert (queued["status"], queued["model"]) == ("queued", "petit:latest")

        assert activate(ai.client, second).status_code == 200
        assert ai.client.delete(f"/api/ai/profiles/{first['id']}").status_code == 200
        for kind in ("summary", "actions"):
            assert ai.job(kind)["model"] == "petit:latest"
        assert other.calls == []
        assert len(ai.server.generations) >= 2

        ai.post("/summary")
        assert ai.job("summary")["model"] == "grand:12b"
        assert other.generations
    finally:
        other.close()


# ----------------------------------------------------------------------
# Migration of the first version
# ----------------------------------------------------------------------
def old_connection(url: str, **values: object) -> dict:
    return {
        "provider": "ollama", "base_url": url, "model": "petit:latest", "context_tokens": 16384,
        "locality": "machine", **values,
    }  # fmt: skip


def old_mode(use: str = "default", **values: object) -> dict:
    return {"use": use, "model": "", "context_tokens": 16384, "connection": None, **values}


def old_installation(tmp_path: Path, default: dict, keys: dict, **modes: dict) -> Settings:
    """A data directory as the first version left it."""
    settings = Settings(_env_file=None, data_dir=tmp_path, log_level="WARNING")
    engine = create_db_engine(settings)
    value = {
        "default": default,
        "keep_alive_seconds": 300,
        "modes": {mode: modes.get(mode, old_mode()) for mode in MODES},
    }
    with session_scope(build_session_factory(engine)) as db:
        db.add(AppSetting(key="ai_settings", value=value))
    engine.dispose()
    path = tmp_path / "ai-secrets.json"
    path.write_text(json.dumps(keys))
    path.chmod(0o600)
    return settings


def test_old_settings_become_the_active_profile(tmp_path: Path) -> None:
    url = "http://127.0.0.1:11434"
    settings = old_installation(
        tmp_path, old_connection(url), {"default": {"key": KEY, "origin": url}}
    )
    for _restart in range(2):
        with TestClient(create_app(settings)) as client:
            found = settings_of(client)
            assert found["active"] == found["profiles"][0]["id"]
            assert profiles_of_modes(found) == [None, None, None]
            assert found["profiles"] == [
                {
                    "id": "default",
                    "name": "Paramétrage principal",
                    "provider": "ollama",
                    "base_url": url,
                    "host": "127.0.0.1",
                    "model": "petit:latest",
                    "context_tokens": 16384,
                    "keep_alive_seconds": 300,
                    "key_saved": True,
                    "locality": "machine",
                }
            ]
            assert client.app.state.ai_settings.connection_for("chat").api_key == KEY
            assert stat.S_IMODE((tmp_path / "ai-secrets.json").stat().st_mode) == 0o600
    # Once deleted, the old settings do not come back.
    with TestClient(create_app(settings)) as client:
        client.delete("/api/ai/profiles/default")
    with TestClient(create_app(settings)) as client:
        assert settings_of(client)["configured"] is False


def test_old_mode_settings_become_assigned_profiles(tmp_path: Path, monkeypatch) -> None:
    url, cloud = "http://127.0.0.1:11434", "https://api.exemple.fr:443"
    bigger = old_mode("model", model="grand:12b", context_tokens=32768)
    remote = old_connection(
        f"{cloud}/v1", provider="openai", model="distant", locality="external"
    )
    settings = old_installation(
        tmp_path,
        old_connection(url),
        {
            "default": {"key": KEY, "origin": url},
            "chat": {"key": "cle-chat", "origin": cloud},
        },
        summary=bigger,
        actions=bigger,
        chat=old_mode("connection", connection=remote),
    )

    # Interrupted between the keys and the database: the next start does it again.
    with monkeypatch.context() as patch:
        patch.setattr(
            "app.services.ai.settings.AppSetting.__init__",
            lambda *_args, **_values: (_ for _ in ()).throw(OSError("coupure")),
        )
        with pytest.raises(OSError, match="coupure"), TestClient(create_app(settings)):
            pass

    with TestClient(create_app(settings)) as client:
        found = settings_of(client)
        # The two modes with the same override share one profile.
        assert [(item["id"], item["name"]) for item in found["profiles"]] == [
            ("default", "Paramétrage principal"),
            ("summary", "Compte-rendu"),
            ("chat", "Chat IA"),
        ]
        assert found["active"] == "default"
        assert profiles_of_modes(found) == ["summary", "summary", "chat"]
        store = client.app.state.ai_settings
        for mode in ("summary", "actions"):
            used = store.connection_for(mode)
            assert (used.model, used.context_tokens, used.api_key) == ("grand:12b", 32768, KEY)
        used = store.connection_for("chat")
        assert (used.provider, used.base_url, used.model) == ("openai", f"{cloud}/v1", "distant")
        assert (used.api_key, used.allow_external) == ("cle-chat", True)
        assert client.get("/api/config").json()["ai"]["locality"] == "external"
        # Every profile owns its key.
        client.delete("/api/ai/profiles/summary")
        assert store.connection_for("summary").api_key == KEY


def test_metadata_address_is_refused(app_client) -> None:
    client, _app = app_client
    for path in ("/api/ai/test", "/api/ai/profiles"):
        body = {"name": "Nuage", **connection("http://169.254.169.254", confirm_external=True)}
        response = client.post(path, json=body)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "ai_forbidden_address"


def test_private_name_that_becomes_public_receives_nothing(monkeypatch, model_server) -> None:
    fake_dns(monkeypatch, {"nas.maison": "93.184.216.34"})
    client = ModelClient(Connection("openai", "http://nas.maison:80/v1", "m", 8192, KEY))
    with pytest.raises(AiError) as caught:
        asyncio.run(client.complete([{"role": "user", "content": "x"}], max_tokens=5))
    assert caught.value.code == "ai_external_unconfirmed"


def test_connection_test_messages(app_client, model_server) -> None:
    client, _app = app_client

    def check(**values: object):
        response = client.post("/api/ai/test", json=connection(model_server.url, **values))
        body = response.json()
        return response.status_code, body.get("error", {}).get("code"), body

    status, _code, body = check(model="")
    assert (status, body["models"]) == (200, ["grand:12b", "petit:latest"])
    status, _code, body = check()
    assert body["message"] == "Connexion réussie : le modèle « petit:latest » est disponible."
    assert check(model="absent")[1] == "ai_model_missing"
    model_server.max_context = 8192
    assert check()[1] == "ai_context_too_large"
    assert "8192" in check()[2]["error"]["message"]
    assert check(context_tokens=8192)[0] == 200

    # An Ollama declared as "OpenAI-compatible" would cut transcripts silently.
    assert "Ollama" in check(provider="openai")[2]["warnings"][0]
    model_server.is_ollama = False
    assert check(provider="openai")[2]["warnings"] == []

    model_server.required_key = "attendue"
    assert check()[1] == "ai_unauthorized"
    model_server.required_key = None
    model_server.redirect_to = "http://127.0.0.1:1/vol"
    assert check(api_key=KEY)[1] == "ai_redirect"
    model_server.redirect_to = None

    closed = FakeModelServer()
    closed.close()
    response = client.post("/api/ai/test", json=connection(closed.url))
    assert response.json()["error"]["code"] == "ai_unreachable"
    assert "Docker" in response.json()["error"]["message"]


def test_models_come_with_their_context(app_client, model_server) -> None:
    client, _app = app_client

    def listed(**values: object) -> dict:
        body = connection(model_server.url, model="", **values)
        response = client.post("/api/ai/models", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    def limits(maximum: int) -> dict:
        return {"model_info": {"faux.context_length": maximum}, "parameters": "temperature 1"}

    model_server.models = ["regle", "geant", "court", "vecteurs", "muet"]
    model_server.details = {
        "geant": limits(262_144),
        "court": limits(8_192),
        "vecteurs": {"capabilities": ["embedding"]},
        # An old server says nothing: the model stays, with the careful size.
        "muet": {"model_info": {}, "parameters": "", "capabilities": None},
    }
    found = listed()
    assert found["listed"] is True
    assert {
        item["name"]: (item["suggested_context"], item["max_context"]) for item in found["models"]
    } == {
        "regle": (16_384, 131_072),  # num_ctx of the server
        "geant": (16_384, 262_144),  # never the maximum
        "court": (8_192, 8_192),
        "muet": (16_384, None),
    }
    model_server.parameters = "num_ctx 32768"
    assert next(m for m in listed()["models"] if m["name"] == "regle")["suggested_context"] == 32768

    # Compatible services: only what they announce.
    model_server.models = ["annonce", "discret"]
    model_server.details = {"annonce": {"max_model_len": 65_536}}
    assert listed(provider="openai")["models"] == [
        {"name": "annonce", "max_context": 65_536, "suggested_context": 65_536},
        {"name": "discret", "max_context": None, "suggested_context": None},
    ]
    model_server.has_list = False
    assert listed(provider="openai") == {"listed": False, "models": []}
    model_server.models = []
    assert listed() == {"listed": True, "models": []}
    assert model_server.generations == []

    closed = FakeModelServer()
    closed.close()
    unreachable = client.post("/api/ai/models", json=connection(closed.url))
    assert unreachable.json()["error"]["code"] == "ai_unreachable"
    metadata = client.post("/api/ai/models", json=connection("http://169.254.169.254"))
    assert metadata.json()["error"]["code"] == "ai_forbidden_address"


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_key_from_the_form_to_the_generation(ai, provider: str, capsys, caplog) -> None:
    """Typed, refused, accepted, saved, used, replaced, removed."""
    client, server = ai.client, ai.server
    logging.getLogger().setLevel("DEBUG")
    server.required_key = KEY
    server.is_ollama = provider == "ollama"

    def models(**values: object) -> tuple[int, str]:
        body = connection(server.url, provider=provider, **values)
        response = client.post("/api/ai/models", json=body)
        return response.status_code, response.json().get("error", {}).get("message", "")

    def generate() -> dict:
        ai.post("/summary")
        return ai.job("summary")

    assert "demande une clé" in models()[1]
    assert "refuse cette clé" in models(api_key="mauvaise")[1]
    assert models(api_key=KEY) == (200, "")

    profile = create(client, "Protégé", server.url, provider=provider, api_key=KEY)
    assert activate(client, profile).status_code == 200
    # The saved key is used without coming back from the browser.
    assert models(profile=profile["id"]) == (200, "")
    server.calls.clear()
    server.reply = lambda _call: Reply("{}", prompt_tokens=2000)
    assert generate()["error_code"] != "ai_unauthorized"
    assert server.generations
    asked = [call for call in server.calls if call.path != "/api/version"]
    assert {call.headers.get("authorization") for call in asked} == {f"Bearer {KEY}"}

    server.required_key = "nouvelle-cle"
    assert "refuse cette clé" in models(profile=profile["id"])[1]
    assert generate()["error_code"] == "ai_unauthorized"
    update(client, profile, server.url, provider=provider, api_key="nouvelle-cle")
    assert generate()["error_code"] != "ai_unauthorized"
    update(client, profile, server.url, provider=provider, clear_api_key=True)
    assert "demande une clé" in models(profile=profile["id"])[1]
    server.calls.clear()
    assert generate()["error_code"] == "ai_unauthorized"
    assert all("authorization" not in call.headers for call in server.calls)
    output = capsys.readouterr().out + caplog.text
    assert KEY not in output and "nouvelle-cle" not in output and "mauvaise" not in output


def test_settings_require_json(app_client, model_server) -> None:
    """A foreign page can post a body without content type, with no CORS preflight."""
    client, _app = app_client
    for path, headers in (
        ("/api/ai/test", {}),
        ("/api/ai/test", {"content-type": "text/plain"}),
        ("/api/ai/models", {"content-type": "text/plain"}),
    ):
        response = client.post(
            path,
            content=json.dumps(connection(model_server.url)),
            headers=headers,
        )
        assert response.status_code == 415
    assert model_server.calls == []


# ----------------------------------------------------------------------
# Client
# ----------------------------------------------------------------------
def run(server: FakeModelServer, provider: str = "ollama", schema=None, **limits: float):
    base = server.url + ("/v1" if provider == "openai" else "")
    client = ModelClient(Connection(provider, base, "petit:latest", 8192), **limits)  # type: ignore[arg-type]
    return asyncio.run(
        client.complete([{"role": "user", "content": "x" * 5_000}], max_tokens=50, schema=schema)
    )


def test_ollama_request_forbids_silent_truncation(model_server) -> None:
    model_server.reply = lambda _call: Reply("Bonjour à tous les participants")
    result = run(model_server, schema={"type": "object"})
    assert (result.text, result.truncated) == ("Bonjour à tous les participants", False)
    body = model_server.generations[-1].body
    assert body["truncate"] is False and body["shift"] is False
    assert body["options"]["num_ctx"] == 8192
    assert body["format"] == {"type": "object"}
    assert "tools" not in body


@pytest.mark.parametrize("provider", ["ollama", "openai"])
@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (Reply("Bonjour à", cut=True, prompt_tokens=2000), "ai_interrupted"),
        (Reply("Bonjour", delay=1.0), "ai_timeout"),
        (Reply("a" * 300, pace=0.05), "ai_timeout"),
        (Reply(status=500, error="CUDA out of memory"), "ai_server_error"),
        (Reply("Bon", error="boom"), "ai_server_error"),
    ],
)
def test_failures(model_server, provider: str, reply: Reply, code: str) -> None:
    model_server.reply = lambda _call: reply
    # Only the timeout cases get short limits: with Ollama the total limit also covers
    # /api/show, and a slow runner would turn the other failures into a timeout.
    short = {"silence_timeout": 0.3, "total_timeout": 0.6}
    limits = short if code == "ai_timeout" else {"total_timeout": 10.0}
    with pytest.raises(AiError) as caught:
        run(model_server, provider, **limits)
    assert caught.value.code == code
    assert "CUDA" not in caught.value.message


def test_context_errors(model_server) -> None:
    model_server.reply = lambda _call: Reply(
        status=400, error="request (7615 tokens) exceeds the available context size (4096 tokens)"
    )
    for provider in ("ollama", "openai"):
        with pytest.raises(ContextExceeded):
            run(model_server, provider)
    # A compatible service which cuts the prompt without saying so is detected.
    model_server.reply = lambda _call: Reply("ok", prompt_tokens=20)
    with pytest.raises(AiError) as caught:
        run(model_server, "openai")
    assert caught.value.code == "ai_prompt_truncated"


def test_openai_options_are_adapted(model_server) -> None:
    def reply(call: Call) -> Reply:
        if "max_tokens" in call.body:
            return Reply(status=400, error="Unsupported parameter: 'max_tokens'")
        if "temperature" in call.body:
            return Reply(status=400, error="temperature is not supported")
        if call.body["response_format"]["type"] == "json_schema":
            return Reply(status=400, error="unknown response_format")
        return Reply("{}", prompt_tokens=2000)

    model_server.reply = reply
    assert run(model_server, "openai", schema={"type": "object"}).text == "{}"
    body = model_server.generations[-1].body
    assert body["max_completion_tokens"] == 50
    assert body["response_format"] == {"type": "json_object"}


def test_old_database_opens(tmp_path: Path) -> None:
    import sqlite3

    from test_vocabulary import OLD_SCHEMA

    with sqlite3.connect(tmp_path / "transcribe.db") as db:
        db.executescript(OLD_SCHEMA)
    settings = Settings(_env_file=None, data_dir=tmp_path, log_level="WARNING")
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/ai/settings").json()["configured"] is False
        assert client.get("/api/transcriptions/ancienne").status_code == 200
