"""What the TLS tests share."""

import ssl


def is_certificate_refusal(error: BaseException) -> bool:
    """
    Whether a failed certificate check caused `error`.

    Use the type, not the message: on macOS and Windows, httpx2 lets the operating system check the
    certificate, and the message is the system's own.
    """
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, ssl.SSLCertVerificationError):
            return True
        cause = cause.__cause__ or cause.__context__
    return False
