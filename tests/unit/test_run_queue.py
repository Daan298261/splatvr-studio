from splatvr_studio.native_process import RunControl
from splatvr_studio.run_queue import ordered_methods, run_queue


def test_first_result_stays_published_when_the_second_fails() -> None:
    seen: list[object] = []

    def ok(_control: RunControl) -> str:
        return "first"

    def bad(_control: RunControl) -> str:
        raise RuntimeError("second failed")

    def later(_control: RunControl) -> str:
        raise AssertionError("third started")

    published, failure = run_queue([ok, bad, later], RunControl(), seen.append)
    assert published == ["first"]
    assert seen == ["first"]
    assert isinstance(failure, RuntimeError)


def test_stop_does_not_start_the_next_method() -> None:
    started: list[str] = []

    def first(control: RunControl) -> str:
        control.request_stop()
        return "first"

    def second(_control: RunControl) -> str:
        started.append("second")
        return "second"

    published, failure = run_queue([first, second], RunControl(), lambda _report: None)
    assert published == ["first"]
    assert started == []
    assert failure is None


def test_equirectangular_keeps_only_ooosplat() -> None:
    selected = ordered_methods(
        ["lingbot-map-v2", "ooosplat", "lingbot-map"], equirectangular=False
    )
    assert selected == ["ooosplat", "lingbot-map", "lingbot-map-v2"]
    assert ordered_methods(selected, equirectangular=True) == ["ooosplat"]
