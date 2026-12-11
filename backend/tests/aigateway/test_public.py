"""The public app (auth_mode=entra) on an Azure AI Gateway: the browser names it in the target
header (``aigateway/<sub>/<rg>/<name>``), and every call runs as the signed-in user, in their own
session, as on APIM (tests/apim/test_public.py has the sign-in and session rules themselves)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from pool_manager import target as target_module
from pool_manager.app import app
from tests.aigateway.fake_aigateway import FakeAiGateway
from tests.apim.fake_apim import SUBSCRIPTION, FakeApim
from tests.apim.test_public import _arm_token, _Public, _user

AIGW = "aigateway/sub/rg/aigw"


@dataclass
class _Cloud(FakeAiGateway, FakeApim):
    """One subscription with both an APIM service and an AI Gateway."""


@pytest.fixture
def cloud() -> _Cloud:
    return _Cloud()


@pytest.fixture
def public(cloud: _Cloud, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Public]:
    def no_state_file(*_: Any, **__: Any) -> None:
        raise AssertionError("the public app must not write a state file")

    monkeypatch.setattr(target_module, "save_target", no_state_file)
    monkeypatch.setattr(target_module, "clear_saved_target", no_state_file)
    yield _Public(cloud)
    app.dependency_overrides.clear()


def _import(public: _Public, cloud: _Cloud, user: str = "alice") -> list[str]:
    accounts = [
        cloud.add_account("aoai-east", deployments=[("gpt6", "gpt-6", "OpenAI")]),
        cloud.add_account(
            "aoai-west", location="westus3", deployments=[("gpt6", "gpt-6", "OpenAI")]
        ),
    ]
    response = public.client.post(
        "/api/deployments/import",
        json={"deployments": [{"account_id": a, "deployment": "gpt6"} for a in accounts]},
        headers=public.headers(user, target=AIGW, write=True),
    )
    assert response.status_code == 200, response.text
    ids: list[str] = response.json()["backend_ids"]
    return ids


def test_the_browser_chooses_an_ai_gateway(public: _Public) -> None:
    capabilities = public.get("/api/aigateway/capabilities", target=AIGW)
    assert capabilities.status_code == 200, capabilities.text
    assert capabilities.json()["gateway_name"] == "aigw"
    # The other product's routes don't answer for it, nor for an APIM target.
    assert public.get("/api/apim/capabilities", target=AIGW).status_code == 409
    assert public.get("/api/aigateway/capabilities").status_code == 409
    target = public.get("/api/target", target=AIGW).json()
    assert (target["product"], target["gateway_name"], target["source"]) == (
        "aigateway",
        "aigw",
        "browser",
    )
    assert (
        public.get("/api/aigateway/capabilities", target="aigateway/sub/rg/Bad").status_code == 400
    )


def test_pools_are_written_with_the_users_own_token(public: _Public, cloud: _Cloud) -> None:
    members = _import(public, cloud)
    body = {
        "title": "GPT-6",
        "members": [
            {"backend_id": member, "priority": index, "weight": 1}
            for index, member in enumerate(members)
        ],
    }
    saved = public.client.put(
        "/api/aigateway/pools/gpt6", json=body, headers=public.headers(target=AIGW, write=True)
    )
    assert saved.status_code == 200, saved.text
    alias = next(
        r for r in cloud.requests if r.method == "PUT" and r.url.path.endswith("/aliases/gpt6")
    )
    assert alias.headers["Authorization"] == f"Bearer {_arm_token(_user('alice'))}"
    # Bob opens the same gateway in a session of his own, with his own token.
    assert [p["id"] for p in public.get("/api/aigateway/pools", "bob", target=AIGW).json()] == [
        "gpt6"
    ]
    assert len(public.sessions) == 2
    bob = f"Bearer {_arm_token(_user('bob'))}"
    assert any(request.headers.get("Authorization") == bob for request in cloud.requests)


def test_choosing_an_ai_gateway_saves_nothing_on_the_server(public: _Public, cloud: _Cloud) -> None:
    cloud.add_aigateway("aigw-dev")
    body = {
        "subscription_id": SUBSCRIPTION,
        "resource_group": "rg-aigw",
        "aigateway_name": "aigw-dev",
    }
    response = public.client.put(
        "/api/aigateway/target", json=body, headers=public.headers(target=None, write=True)
    )
    assert response.status_code == 200, response.text
    assert response.json()["source"] == "browser" and response.json()["product"] == "aigateway"
    listed = public.get(
        f"/api/aigateway/target/gateways?subscription_id={SUBSCRIPTION}", target=None
    ).json()
    assert [item["name"] for item in listed] == ["aigw-dev"]


def test_setup_grants_foundry_user_as_the_user(public: _Public, cloud: _Cloud) -> None:
    _import(public, cloud)
    report = public.get("/api/setup", target=AIGW).json()
    assert report["product"] == "aigateway" and report["mode"] == "public"
    checks = {check["id"]: check for check in report["checks"]}
    west = next(key for key in checks if key.startswith("foundry_access:") and "west" in key)
    assert checks[west]["request"]["role"] == "Foundry User"
    granted = public.client.post(
        "/api/setup/foundry-access/grant",
        json={"account_ids": [checks[west]["subject"]]},
        headers=public.headers(target=AIGW, write=True),
    )
    assert granted.status_code == 200, granted.text
    put = next(r for r in cloud.requests if r.method == "PUT" and "roleAssignments/" in r.url.path)
    assert put.headers["Authorization"] == f"Bearer {_arm_token(_user('alice'))}"


def test_the_test_key_is_the_users_and_the_call_goes_to_the_gateway(
    public: _Public, cloud: _Cloud
) -> None:
    members = _import(public, cloud)
    body = {
        "members": [{"backend_id": m, "priority": i, "weight": 1} for i, m in enumerate(members)]
    }
    public.client.put(
        "/api/aigateway/pools/gpt6", json=body, headers=public.headers(target=AIGW, write=True)
    ).raise_for_status()
    headers = public.headers(target=AIGW, write=True)
    assert public.client.post("/api/aigateway/keys", headers=headers).status_code == 200
    key = public.client.post("/api/aigateway/keys/pool-test/secret", headers=headers).json()
    call = public.client.post(
        "/api/aigateway/pools/gpt6/test",
        json={"body": {"messages": []}, "key": key["primary_key"]},
        headers=headers,
    )
    assert call.status_code == 200, call.text
    assert httpx.URL(call.json()["url"]).host.endswith(".ai.gateway.azure.com")
    listed = next(
        r for r in cloud.requests if r.method == "POST" and r.url.path.endswith("/listSecrets")
    )
    assert listed.headers["Authorization"] == f"Bearer {_arm_token(_user('alice'))}"
