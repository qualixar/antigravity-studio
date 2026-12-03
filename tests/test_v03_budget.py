"""budget: per-project spend ledger and cap, stored in <project>/.studio/budget.json."""

from __future__ import annotations

import json
import threading

import pytest

from antigravity_studio import budget
from antigravity_studio.errors import ErrorClass, StudioError


def test_fresh_project_has_default_cap_and_no_spend(tmp_path):
    status = budget.status(tmp_path)
    assert status["ok"] is True
    assert status["cap_usd"] == 25.0 and status["spent_usd"] == 0.0 and status["remaining_usd"] == 25.0
    assert status["entries"] == 0 and status["recent"] == []
    assert not (tmp_path / ".studio" / "budget.json").exists()  # reading never writes


def test_reserve_records_an_entry_and_adds_up(tmp_path):
    budget.check_and_reserve(tmp_path, "image", "gemini-nano-banana-2.1", 0.0336, now="2026-12-03T10:00:00Z")
    out = budget.check_and_reserve(
        tmp_path, "video", "gemini-omni-1.2-flash", 0.7, estimate=False, lane="K", now="2026-12-03T10:01:00Z")
    assert out["spent_usd"] == pytest.approx(0.7336) and out["entries"] == 2
    data = json.loads((tmp_path / ".studio" / "budget.json").read_text(encoding="utf-8"))
    assert data["cap_usd"] == 25.0 and len(data["entries"]) == 2
    assert data["entries"][1] == {
        "ts": "2026-12-03T10:01:00Z", "stage": "video", "model": "gemini-omni-1.2-flash",
        "usd": 0.7, "estimate": False, "lane": "K"}
    assert data["entries"][0]["estimate"] is True and data["entries"][0]["lane"] == "K"


def test_passing_the_cap_raises_quota_spend_cap_and_records_nothing(tmp_path):
    budget.set_cap(tmp_path, 1.0)
    budget.check_and_reserve(tmp_path, "video", "gemini-omni-1.2-flash", 0.9)
    with pytest.raises(StudioError) as exc:
        budget.check_and_reserve(tmp_path, "video", "gemini-omni-1.2-flash", 0.2)
    failure = exc.value.failure
    assert failure.error_class is ErrorClass.QUOTA and failure.code == "spend_cap"
    assert failure.message == "This step would pass your project's spending limit of $1.00."
    assert failure.action == ("Raise the limit with agstudio budget set-cap, "
                              "or use Google Flow credits for this step.")
    assert budget.status(tmp_path)["spent_usd"] == pytest.approx(0.9)


def test_exactly_reaching_the_cap_is_allowed(tmp_path):
    budget.set_cap(tmp_path, 1.0)
    budget.check_and_reserve(tmp_path, "image", "m", 0.5)
    assert budget.check_and_reserve(tmp_path, "image", "m", 0.5)["remaining_usd"] == 0.0


def test_set_cap_keeps_the_ledger(tmp_path):
    budget.check_and_reserve(tmp_path, "image", "m", 2.0)
    out = budget.set_cap(tmp_path, 10.0)
    assert out["cap_usd"] == 10.0 and out["spent_usd"] == 2.0 and out["remaining_usd"] == 8.0


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf")])
def test_bad_cap_is_rejected(tmp_path, bad):
    with pytest.raises(StudioError) as exc:
        budget.set_cap(tmp_path, bad)
    assert exc.value.failure.error_class is ErrorClass.FIX_INPUT


@pytest.mark.parametrize("bad", [-0.01, float("nan"), float("inf")])
def test_bad_amount_is_rejected(tmp_path, bad):
    with pytest.raises(StudioError) as exc:
        budget.check_and_reserve(tmp_path, "image", "m", bad)
    assert exc.value.failure.error_class is ErrorClass.FIX_INPUT


def test_corrupt_ledger_is_reported_and_left_alone(tmp_path):
    path = tmp_path / ".studio" / "budget.json"
    path.parent.mkdir()
    path.write_text("{oops", encoding="utf-8")
    with pytest.raises(StudioError) as exc:
        budget.check_and_reserve(tmp_path, "image", "m", 0.1)
    assert exc.value.failure.error_class is ErrorClass.FIX_INPUT and exc.value.failure.code == "bad_budget_file"
    assert path.read_text(encoding="utf-8") == "{oops"


def test_malformed_ledger_shape_is_reported(tmp_path):
    path = tmp_path / ".studio" / "budget.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"cap_usd": "lots", "entries": []}), encoding="utf-8")
    with pytest.raises(StudioError) as exc:
        budget.status(tmp_path)
    assert exc.value.failure.code == "bad_budget_file"


def test_spent_is_always_the_sum_of_entries(tmp_path):
    for _ in range(3):
        budget.check_and_reserve(tmp_path, "image", "m", 0.1)
    data = json.loads((tmp_path / ".studio" / "budget.json").read_text(encoding="utf-8"))
    data["spent_usd"] = 99  # a hand edit must not make the ledger lie
    (tmp_path / ".studio" / "budget.json").write_text(json.dumps(data), encoding="utf-8")
    assert budget.status(tmp_path)["spent_usd"] == pytest.approx(0.3)


def test_recent_shows_the_last_five(tmp_path):
    for i in range(7):
        budget.check_and_reserve(tmp_path, f"s{i}", "m", 0.01)
    recent = budget.status(tmp_path)["recent"]
    assert [e["stage"] for e in recent] == ["s2", "s3", "s4", "s5", "s6"]


def test_concurrent_reservations_never_pass_the_cap(tmp_path):
    budget.set_cap(tmp_path, 1.0)
    outcomes: list[bool] = []

    def worker():
        try:
            budget.check_and_reserve(tmp_path, "image", "m", 0.1)
            outcomes.append(True)
        except StudioError:
            outcomes.append(False)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count(True) == 10
    assert budget.status(tmp_path)["spent_usd"] == pytest.approx(1.0)


def test_release_gives_back_a_reservation_exactly_once(tmp_path):
    """Review LOW 22: a call that failed before Google accepted it must not eat the cap."""
    budget.set_cap(tmp_path, 2.0)
    first = budget.check_and_reserve(tmp_path, "video", "m", 1.05, now="2026-12-03T10:00:00Z")
    second = budget.check_and_reserve(tmp_path, "video", "m", 0.5, now="2026-12-03T10:01:00Z")
    assert second["spent_usd"] == pytest.approx(1.55)
    after = budget.release(tmp_path, first["reservation"])
    assert after["spent_usd"] == pytest.approx(0.5) and after["remaining_usd"] == pytest.approx(1.5)
    again = budget.release(tmp_path, first["reservation"])  # a second release changes nothing
    assert again["spent_usd"] == pytest.approx(0.5)
    data = json.loads((tmp_path / ".studio" / "budget.json").read_text(encoding="utf-8"))
    assert data["spent_usd"] == pytest.approx(0.5) and len(data["entries"]) == 2  # the history is kept
    assert data["entries"][0]["released"] is True and "released" not in data["entries"][1]
    budget.check_and_reserve(tmp_path, "video", "m", 1.4)  # the freed money is spendable again
    with pytest.raises(StudioError):
        budget.check_and_reserve(tmp_path, "video", "m", 0.2)


def test_release_of_two_identical_reservations_frees_one_at_a_time(tmp_path):
    a = budget.check_and_reserve(tmp_path, "image", "m", 0.1, now="2026-12-03T10:00:00Z")["reservation"]
    b = budget.check_and_reserve(tmp_path, "image", "m", 0.1, now="2026-12-03T10:00:00Z")["reservation"]
    assert a == b
    assert budget.release(tmp_path, a)["spent_usd"] == pytest.approx(0.1)
    assert budget.release(tmp_path, b)["spent_usd"] == pytest.approx(0.0)


def test_release_of_an_unknown_reservation_is_a_no_op(tmp_path):
    budget.check_and_reserve(tmp_path, "image", "m", 0.1)
    out = budget.release(tmp_path, {"ts": "x", "stage": "image", "model": "m", "usd": 0.1, "lane": "K"})
    assert out["spent_usd"] == pytest.approx(0.1)
    assert budget.release(tmp_path / "empty", {"usd": 1})["spent_usd"] == 0.0
