"""Étiquette « fonctionnalité » des lignes du journal."""
import asyncio

from app import log_context


def test_current_feature_is_empty_outside_a_pass_and_restored_after() -> None:
    assert log_context.current() == ""
    with log_context.for_feature("excavations"):
        assert log_context.current() == "excavations"
    assert log_context.current() == ""


def test_feature_is_isolated_between_concurrent_tasks() -> None:
    async def read(fid: str) -> str:
        with log_context.for_feature(fid):
            await asyncio.sleep(0)
            return log_context.current()

    async def both() -> list[str]:
        return list(await asyncio.gather(read("hackings"), read("minings")))

    assert asyncio.run(both()) == ["hackings", "minings"]
