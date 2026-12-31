"""A read-only check of this installation in plain words (#107). Nothing is created, repaired or
contacted; `live` alone adds one request to the configured model."""
from modules.doctor.finding import Env
from modules.doctor.report import as_data, counts, exit_code, render, run

__all__ = ["Env", "as_data", "counts", "exit_code", "render", "run"]
