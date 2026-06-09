"""CSV data logger.

Writes one row per processed sample with raw, filtered, baseline, deviation
and classification state. Files are written to ./logs/ by default with a
timestamped filename so multiple sessions don't overwrite each other.

The logger flushes every N rows so that recent data is still on disk if
the application crashes mid-session.
"""

from __future__ import annotations

import csv
import datetime as dt
import os
from typing import Optional, TextIO

from .classifier import GazeState
from .signal_processor import ProcessedSample


class CsvLogger:
    HEADERS = [
        "host_time", "sample_index",
        "raw_mv", "filtered_mv", "baseline_mv", "deviation_mv",
        "state",
    ]

    def __init__(self, output_dir: str = "logs") -> None:
        self.output_dir = output_dir
        self._file: Optional[TextIO] = None
        self._writer: Optional[csv.writer] = None
        self._row_count = 0
        self._flush_every = 200
        self._path: Optional[str] = None

    @property
    def is_open(self) -> bool:
        return self._file is not None

    @property
    def path(self) -> Optional[str]:
        return self._path

    def open(self) -> str:
        if self._file is not None:
            return self._path or ""
        os.makedirs(self.output_dir, exist_ok=True)
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        self._path = os.path.join(self.output_dir, f"eog_session_{ts}.csv")
        self._file = open(self._path, "w", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        self._writer.writerow(self.HEADERS)
        self._row_count = 0
        return self._path

    def close(self) -> None:
        if self._file is None:
            return
        try:
            self._file.flush()
            self._file.close()
        finally:
            self._file = None
            self._writer = None
            self._path = None
            self._row_count = 0

    def write(self, sample: ProcessedSample, state: GazeState) -> None:
        if self._writer is None:
            return
        self._writer.writerow([
            f"{sample.host_time:.4f}",
            sample.index,
            f"{sample.raw_mv:.2f}",
            f"{sample.filtered_mv:.3f}",
            f"{sample.baseline_mv:.3f}",
            f"{sample.deviation_mv:.3f}",
            state.name,
        ])
        self._row_count += 1
        if self._row_count % self._flush_every == 0 and self._file is not None:
            self._file.flush()
