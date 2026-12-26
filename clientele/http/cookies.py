from __future__ import annotations

import http.cookiejar
import typing


class SendOnlyPolicy(http.cookiejar.DefaultCookiePolicy):
    """
    Sends the cookies that a jar has already, but doesn't store the cookies of a response. A client is
    often used for many users, and one user's session cookie must not go out with another's request.
    """

    def set_ok(self, cookie: http.cookiejar.Cookie, request: typing.Any) -> bool:
        return False
