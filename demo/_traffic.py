from time import monotonic


def format_bytes(size: int) -> str:
    return f"{size / (1024 ** 2):,.2f} MiB（{size:,} B）"


class TransferReport:
    """Display cumulative totals without writing a line for every packet."""

    def __init__(self):
        self._next_update = 0.0
        self._last_line: str | None = None

    def show(self, line: str, *, force: bool = False) -> None:
        now = monotonic()
        if line == self._last_line or (not force and now < self._next_update):
            return
        print(line, flush=True)
        self._last_line = line
        self._next_update = now + 1.0
