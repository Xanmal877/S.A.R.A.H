"""Judges a months-long run."""
from scripts import scenario_judge


def report(name, args, scenario, found) -> tuple:
    return scenario_judge.report(name, args, scenario, found)
