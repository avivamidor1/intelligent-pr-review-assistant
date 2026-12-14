"""Throwaway (M8.6): a deliberately failing test, to check that CI goes red. Never merged."""


def test_ci_gate_fails_on_purpose() -> None:
    expected, actual = "green", "red"
    assert actual == expected, "M8.6 gate check: this test fails on purpose"
