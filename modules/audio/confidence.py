"""When a transcript is too uncertain to act on without asking."""
# The limits faster-whisper's transcribe() uses by default (log_prob_threshold,
# no_speech_threshold, compression_ratio_threshold; openai/whisper's values).
# They have not been tuned on the owner's microphone.
MIN_AVG_LOGPROB = -1.0
MAX_NO_SPEECH_PROB = 0.6
MAX_COMPRESSION_RATIO = 2.4

CHECKS = (
    ("avg_logprob", lambda value: value < MIN_AVG_LOGPROB, "low average log probability"),
    ("no_speech_prob", lambda value: value > MAX_NO_SPEECH_PROB, "probably not speech"),
    ("compression_ratio", lambda value: value > MAX_COMPRESSION_RATIO, "repetitive transcript"),
)


def doubt(segments) -> str:
    """Why any segment is uncertain, or ''."""
    for segment in segments:
        for name, fails, reason in CHECKS:
            value = getattr(segment, name, None)
            if value is not None and fails(value):
                return reason
    return ""
