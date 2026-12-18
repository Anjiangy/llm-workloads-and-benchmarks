"""Small synthetic falsification cases. No device results are inferred here."""

import copy

import pytest
from vllm_hust_benchmark.bio_service.audit import reconcile
from vllm_hust_benchmark.bio_service.common import identity, save, seal, verify_seal
from vllm_hust_benchmark.bio_service.oracle import score


def example():
    case = dict(payload={"prompts": [[7]]}, tokens=[3], logprob=[-1.0], tolerance=0.05)
    response = {
        "outputs": [
            dict(
                prompt_token_ids=[7],
                token_ids=[3],
                finish_reason="length",
                logprobs=[{"3": -1.0}],
            )
        ]
    }
    client = dict(
        id="a",
        echo="a",
        case="demo",
        action="call",
        state="ok",
        status=200,
        started=2,
        sent=3,
        ended=16,
        body=response,
        response_sha256="receipt",
    )
    peer = dict(
        id="a",
        input_sha256=identity(case["payload"]),
        received=4,
        active_before=0,
        status=200,
        events=[
            ["queued", 5, None],
            ["admit", 6, "e"],
            ["added", 7, "e"],
            ["finished", 10, "e"],
        ],
        responding=11,
        closed=12,
        response_sha256="receipt",
        body_sha256=identity(response),
    )
    return client, peer, {"cases": {"demo": case}}


def test_reconcile_handles_detached_client():
    c, s, f = example()
    assert reconcile([c], [s], f, 1, 17, 1)[0]["quality"]["passed"]
    c.pop("body")
    c.update(state="timeout", ended=6)
    result = reconcile([c], [s], f, 1, 17, 1)[0]
    assert result["finish"] > c["ended"] and "quality" not in result


@pytest.mark.parametrize(
    "fault",
    ["id", "echo", "started", "ended", "sent", "status", "state", "response_sha256"],
)
def test_damaged_client(fault):
    c, s, f = example()
    c[fault] = -1
    with pytest.raises(ValueError):
        reconcile([c], [s], f, 1, 17, 1)


def test_missing_duplicate_and_reused_engine_id():
    c, s, f = example()
    for clients, peers in (
        ([c], []),
        ([c, c], [s]),
        ([c], [s, s]),
        ([c, c | dict(id="b", echo="b")], [s, s | dict(id="b")]),
    ):
        with pytest.raises(ValueError):
            reconcile(clients, peers, f, 1, 17, 1)
    s["events"][1][1] = 14
    with pytest.raises(ValueError):
        reconcile([c], [s], f, 1, 17, 1)


@pytest.mark.parametrize(
    "mutation",
    [
        dict(token_ids=[5]),
        dict(logprobs=[{"3": float("nan")}]),
        dict(logprobs=[{"3": -1.1}]),
        dict(finish_reason="abort"),
        dict(prompt_token_ids=[8]),
    ],
)
def test_quality_controls(mutation):
    c, s, f = example()
    response = copy.deepcopy(c["body"])
    response["outputs"][0].update(mutation)
    assert not score(f["cases"]["demo"], response)["passed"]


def test_sealed_directory_is_exact(tmp_path):
    save(tmp_path / "accepted.json", {"val": 1})
    save(tmp_path / "seal.json", seal(tmp_path))
    verify_seal(tmp_path)
    save(tmp_path / "unexpected.json", {})
    with pytest.raises(ValueError):
        verify_seal(tmp_path)
