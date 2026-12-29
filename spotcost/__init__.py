"""Match hourly electricity consumption with Danish day-ahead prices."""


class DataError(ValueError):
    """The input cannot be interpreted without guessing."""
