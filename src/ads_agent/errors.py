"""Errors the CLI knows how to show in plain words."""

from __future__ import annotations


class AdsAgentError(Exception):
    """Base class. The message is written for the person running the tool.

    ``command`` is what fixes it, like "setup --only google". The terminal prints it after
    the message; the page has buttons instead.
    """

    def __init__(self, message: str = "", *, command: str | None = None) -> None:
        super().__init__(message)
        self.command = command


class NotConfiguredError(AdsAgentError):
    """A connection the command needs was never set up."""


class AuthError(AdsAgentError):
    """A sign-in or key is missing, expired or rejected."""

    def __init__(
        self, message: str, *, reason: str | None = None, command: str | None = None
    ) -> None:
        super().__init__(message, command=command)
        self.reason = reason


class ApiError(AdsAgentError):
    """A remote API returned an error."""

    def __init__(
        self,
        service: str,
        status: int,
        message: str,
        details: object = None,
        reason: str | None = None,
    ) -> None:
        super().__init__(f"{service} returned {status}: {message}")
        self.service = service
        self.status = status
        self.details = details
        self.reason = reason


class ApiDisabledError(ApiError):
    """The service is switched off in the owner's Google Cloud project."""

    def __init__(self, service: str, status: int, message: str, details: object = None) -> None:
        super().__init__(service, status, message, details, reason="SERVICE_DISABLED")
        self.args = (
            f"The {service} is switched off in your Google project. Switch it on in the Google "
            "Cloud console (APIs & Services → Library), wait a minute and try again.",
        )


class PolicyError(AdsAgentError):
    """A change broke a rule and must not be sent."""


class ModelOutputError(AdsAgentError):
    """The agent's answer could not be used (refused, cut off, or not valid JSON)."""


class ModelUnavailableError(AdsAgentError):
    """The AI company didn't answer: a limit is used up, there is no internet, or it is still
    overloaded after the agent waited and asked again."""
