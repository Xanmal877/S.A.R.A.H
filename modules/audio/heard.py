"""What the transcriber understood."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Heard:
    text: str
    doubt: str = ""  # why the transcript is uncertain, '' when it is not
