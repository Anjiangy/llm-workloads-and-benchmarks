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


def open_window():
    from vllm_hust_benchmark.bio_service.load import token

    spec = dict(rate=4, kind="open", seconds=1, repeat=0)
    mem = dict(peak_allocated_bytes=1, peak_reserved_bytes=2, rss_bytes=3)
    w = dict(index=1, begin=10**9, end=2 * 10**9, after=dict(ns=3 * 10**9, worker=mem))
    clients, results = {}, {}
    for i, duration in enumerate([100, 140, 50, 600]):
        uid = token(1, i)
        due = 10**9 + i * 250000000
        c = dict(
            due=due,
            action="call",
            started=due,
            sent=due + 1,
            ended=due + duration * 10**6,
            state="ok",
        )
        clients[uid] = c
        results[uid] = dict(
            latency_ms=duration,
            queue_ms=1,
            engine_ms=duration - 1,
            admit=due,
            finish=c["ended"],
            quality=dict(passed=True, tokens=8),
        )
    return (
        spec,
        w,
        clients,
        results,
        dict(slo_ms=120, p99_min_s=30, p99_min_n=100, late_ms=50),
        {},
    )


def test_cutoff_excludes_drain_and_slow_work():
    from vllm_hust_benchmark.bio_service.capacity import reduce_window

    r = reduce_window(*open_window())
    assert r["goodput_s"] == 2 and r["jobs_s"] == 3 and r["tokens_s"] == 24
    assert r["at_cutoff"] == {"ok": 3, "inflight": 1} and r["after_drain"] == {"ok": 4}
    assert r["latency_ms"]["99"] is None and r["latency_ms"]["95"] == 600
    assert not r["qualifies"]


def test_missed_arrival_requires_receipt():
    from vllm_hust_benchmark.bio_service.capacity import reduce_window

    args = open_window()
    c = args[2].pop("w001-000003")
    with pytest.raises(ValueError):
        reduce_window(*args)
    args[-1]["w001-000003"] = dict(state="missed", due=c["due"], observed=2000000001)
    r = reduce_window(*args)
    assert r["not_sent"] == 1 and r["sent"] == 3 and not r["qualifies"]


def test_bad_work_and_clock_block_goodput():
    from vllm_hust_benchmark.bio_service.capacity import reduce_window

    args = open_window()
    args[3]["w001-000000"]["quality"]["passed"] = False
    with pytest.raises(ValueError):
        reduce_window(*args)
    args = open_window()
    args[1]["end"] += 1
    with pytest.raises(ValueError):
        reduce_window(*args)


def test_budget_and_reverse_sweep():
    from vllm_hust_benchmark.bio_service.load import capacity_plan

    p = capacity_plan([1, 2], [1, 3], 4, 2, 6, 1500, [3, 40])
    assert [k["rate"] for k in p["windows"] if k["kind"] == "open"] == [1, 3, 3, 1]
    with pytest.raises(ValueError):
        capacity_plan([2, 2], [4], 2, 1, 5, 100, None)
