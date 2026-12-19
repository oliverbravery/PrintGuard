"""The shipped verifier and example layer plugin in the hub's worker sandbox."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from printguard.engine import plugins, urls
from printguard.engine.registry import Plugin
from printguard.server.plugins import WasmPluginRuntime

ROOT = Path(__file__).resolve().parents[1]
LOCAL = "http://localhost:11434/v1/chat/completions"
CLOUD = "https://vision.example/v1/chat/completions"
PICTURE = "data:image/jpeg;base64,AAAA"


def installed(directory: str) -> Plugin:
    """Load the permissions and worker as shipped."""
    path = ROOT / directory
    manifest = plugins.sanitise_manifest(json.loads((path / "plugin.json").read_text()))
    return Plugin(
        id=manifest["id"],
        manifest=manifest,
        granted=manifest["permissions"],
        sources={"worker.js": (path / "worker.js").read_text()},
        source={},
        digests={},
    )


@pytest.fixture(scope="module")
def runtime() -> WasmPluginRuntime:
    """Compile QuickJS once for these checks."""
    return WasmPluginRuntime()


@pytest.fixture
async def verifier(runtime: WasmPluginRuntime):
    """Start the official worker without a destination."""
    plugin = installed("plugins/second-opinion")
    await runtime.reload([plugin], set())
    try:
        yield plugin
    finally:
        await runtime.close()


async def test_photos_need_an_explicit_destination_and_keys_need_the_exact_https_address(runtime, verifier):
    request = {"jpeg": PICTURE}
    assert await runtime.check(verifier, "verify", request) == "unsure"
    verifier.config = {"endpoint": CLOUD, "model": "example", "authentication": CLOUD}
    assert await runtime.check(verifier, "verify", request) == "unsure"
    verifier.secrets = {"api_key": "private-key"}
    reply = await runtime.check(verifier, "verify", request)
    assert reply["http"]["headers"] == {"Authorization": "Bearer {{secret.api_key}}"}
    assert "private-key" not in json.dumps(reply)
    assert urls.allowed(CLOUD, verifier.manifest["urls"])
    assert not urls.allowed("https://vision.example/v1/files", verifier.manifest["urls"])
    verifier.config["endpoint"] = "https://another.example/v1/chat/completions"
    assert await runtime.check(verifier, "verify", request) == "unsure"
    verifier.config.update(endpoint=LOCAL, authentication=LOCAL)
    assert await runtime.check(verifier, "verify", request) == "unsure"


async def test_local_checks_send_only_camera_and_selected_reference_without_credentials(runtime, verifier):
    verifier.config = {"endpoint": LOCAL, "model": "example", "authentication": "none"}
    verifier.secrets = {"api_key": "private-key"}
    request = {
        "jpeg": PICTURE,
        "latest_jpeg": PICTURE + "BBBB",
        "print": {"preview": PICTURE + "CCCC", "meta": {"name": "private"}, "thumbnail": "private-thumbnail"},
        "context": {"note": "Layer 7", "image": PICTURE + "DDDD"},
    }
    reply = await runtime.check(verifier, "verify", request)
    http = plugins.fill_secrets(reply["http"], verifier.secrets)
    assert http["url"] == LOCAL and urls.allowed(LOCAL, verifier.manifest["urls"])
    assert http["headers"] == {} and http["method"] == "POST"
    assert http["json"]["model"] == "example"
    content = http["json"]["messages"][1]["content"]
    assert [item["image_url"]["url"] for item in content if item["type"] == "image_url"] == [
        request["jpeg"], request["latest_jpeg"], request["context"]["image"]
    ]
    assert "private" not in json.dumps(http)


async def test_example_shares_the_slicer_observation_and_no_gcode(runtime, verifier):
    example = installed("docs/examples/layer-supports")
    await runtime.reload([verifier, example], set())
    layer = {"layer": 7, "layers": 10, "preview": PICTURE, "gcode": "; FEATURE: Support interface\nG1 X99"}
    context = await runtime.check(example, "context", {"print": layer})
    assert context == {"note": "Layer 7 of 10. The slicer marks support structures on this layer.", "image": PICTURE}
    assert await runtime.check(example, "context", {"print": None}) == {}
    verifier.config = {"endpoint": LOCAL, "model": "example", "authentication": "none"}
    reply = await runtime.check(verifier, "verify", {"jpeg": PICTURE, "context": context})
    assert context["note"] in json.dumps(reply) and "G1 X99" not in json.dumps(reply)


@pytest.mark.parametrize("verdict", ["confirmed", "dismissed", "unsure"])
async def test_one_complete_verdict(runtime, verifier, verdict):
    choice = {"finish_reason": "stop", "message": {"content": verdict}}
    response = {"status": 200, "body": {"choices": [choice]}}
    assert await runtime.check(verifier, "verify", {"response": response}) == verdict
    choice["finish_reason"] = "length"
    assert await runtime.check(verifier, "verify", {"response": response}) == "unsure"


@pytest.mark.parametrize("body", [None, {}, "dismissed", {"choices": [None]}, {"choices": [{"finish_reason": "stop", "message": {"content": "dismissed, probably"}}]}])
async def test_malformed_answers_cannot_suppress_a_push(runtime, verifier, body):
    assert await runtime.check(verifier, "verify", {"response": {"status": 200, "body": body}}) == "unsure"
    assert verifier.enabled


async def test_decisions_share_one_request_and_never_disclose_unselected_inputs(runtime, verifier):
    url = "https://openrouter.ai/api/v1/decisions"
    verifier.config = {"endpoint": url, "authentication": url, "model": "google/gemini-decision-2"}
    verifier.secrets = {"api_key": "key-private"}
    image = "data:image/jpeg;base64," + "A" * 109228
    request = {"identify": True, "jpeg": image, "latest_jpeg": image, "print": {"preview": image, "gcode": None, "thumbnail": "private"}}
    http = (await runtime.check(verifier, "verify", request))["http"]
    assert urls.allowed(url, verifier.manifest["urls"]) and http["url"] == url
    assert set(http["json"]) == {"model", "state", "questions"}
    assert json.dumps(http).count(image) == 3 and "private" not in json.dumps(http)
    question = http["json"]["questions"]["print"]
    assert question["type"] == "choice"
    probabilities = {key: float(key == "spaghetti") for key in question["criteria"]}
    answer = {"type": "choice", "choice": "spaghetti", "probabilities": probabilities}
    response = {"status": 200, "body": {"answers": {"print": answer}}}
    result = await runtime.check(verifier, "verify", {"response": response, "identify": True})
    assert result == {"verdict": "confirmed", "failure_type": "spaghetti"}
    assert await runtime.check(verifier, "verify", {"response": response}) == "unsure"


async def test_decisions_need_a_valid_probability_distribution_before_dismissing(runtime, verifier):
    verifier.config = {"endpoint": "https://openrouter.ai/api/v1/decisions"}
    answer = {"type": "choice", "choice": "dismissed", "probabilities": {"dismissed": 1, "confirmed": 0, "unsure": 0}}
    async def verdict(**patch):
        body = {"answers": {"print": {**answer, **patch}}}
        return await runtime.check(verifier, "verify", {"response": {"status": 200, "body": body}})
    assert await verdict() == "dismissed"
    assert await verdict(type="refusal") == "unsure"
    assert await verdict(confidence=0.05) == "unsure"
    assert await verdict(probabilities={"dismissed": 0.85, "confirmed": 0.1, "unsure": 0.05}) == "dismissed"
    assert await verdict(probabilities={"dismissed": 0.84, "confirmed": 0.1, "unsure": 0.06}) == "unsure"
    for bad in (None, {"dismissed": 1}, {"dismissed": 1, "confirmed": 1, "unsure": 0},
                {"dismissed": "1", "confirmed": 0, "unsure": 0}, {"dismissed": 0.6, "confirmed": 0.4, "unsure": 0}):
        assert await verdict(probabilities=bad) == "unsure"


async def test_chat_identifies_a_failure_only_when_requested(runtime, verifier):
    response = {"status": 200, "body": {"choices": [{"finish_reason": "stop", "message": {"content": "detachment"}}]}}
    assert await runtime.check(verifier, "verify", {"response": response}) == "unsure"
    assert await runtime.check(verifier, "verify", {"response": response, "identify": True}) == {"verdict": "confirmed", "failure_type": "detachment"}
