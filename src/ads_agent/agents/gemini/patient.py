"""One request to Gemini: asked again when Google is too busy, and in plain words when it fails.

A review is several requests, and each can meet a busy moment. On December 25, 2026, the free
Gemini 3.8 Flash was too busy for three of four. So each request is asked again on its own, after
pauses that get longer: whoever starts the review anew throws away what the earlier requests found.

Google's library can ask again as well. But it does so without a word, and also when the questions
for today are used up.
"""

from __future__ import annotations

import re
from asyncio import sleep
from collections.abc import AsyncGenerator, Callable
from time import monotonic

import httpx2
from google.adk.models.google_llm import Gemini
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import errors

from ads_agent.connectors.http import NO_CONNECTION
from ads_agent.errors import AdsAgentError, AuthError, ModelUnavailableError
from ads_agent.report.wording import many

SETUP = "setup --only model"
TRIES = 5  # for one request; a busy signal uses up a free question, too
FIRST_PAUSE = 30.0  # seconds, then twice as long each time
PATIENCE = 600.0  # seconds that a whole review may lose this way
TIME_LIMIT = 300.0  # seconds for one request; left alone, Google's library waits forever


class PatientGemini(Gemini):
    """ADK's Gemini. When Google has too much to do, it waits, says so, and asks again."""

    say: Callable[[str], None]
    left: float = PATIENCE

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        for number in range(1, TRIES + 1):
            started = monotonic()
            try:
                async for response in super().generate_content_async(llm_request, stream):
                    yield response
                return
            except (errors.APIError, httpx2.TimeoutException, TimeoutError) as exc:
                pause = _pause(exc, number)
                self.left -= monotonic() - started
                if pause is None or number == TRIES or pause > self.left:
                    raise
                self.left -= pause
                why = _too_much(exc)
            self.say(f"{why} Asking again in {_soon(pause)}")
            await sleep(pause)
            self.say("")


def _pause(exc: Exception, number: int) -> float | None:
    """Seconds until it is worth asking again. None: waiting a little doesn't help."""
    pause = FIRST_PAUSE * 2 ** (number - 1)
    if not isinstance(exc, errors.APIError) or exc.code >= 500:
        return pause
    if exc.code != 429 or _for_today(exc):
        return None
    told = re.search(r"'retryDelay': '(\d+(?:\.\d+)?)s'", str(exc.details))
    if told is None:
        return pause
    return max(float(told[1]) + 1, 0 if number == 1 else pause)  # Google's own word comes first


def _for_today(exc: errors.APIError) -> bool:
    """Google counts requests per minute and per day, and mostly says which limit it was."""
    return "PerDay" in str(exc.details)


def _too_much(exc: Exception) -> str:
    """Says whose questions are too many: everybody's or the owner's own."""
    if not isinstance(exc, errors.APIError):
        return f"Gemini didn't answer within {_soon(TIME_LIMIT)}."
    if exc.code == 429:
        return "Gemini allows only a few questions a minute."
    if exc.code == 503:
        return "Too many people are using Gemini right now."
    return "Gemini has a problem right now."


def _soon(seconds: float) -> str:
    return f"{seconds:.0f} seconds" if seconds < 90 else many(round(seconds / 60), "minute")


def in_words(exc: Exception) -> AdsAgentError:
    """What the owner reads when there is no answer."""
    if isinstance(exc, (httpx2.TimeoutException, TimeoutError)):
        return ModelUnavailableError(f"{_too_much(exc)} Try again later.")
    if not isinstance(exc, errors.APIError):
        return ModelUnavailableError(NO_CONNECTION)
    if exc.code in (401, 403) or "API_KEY_INVALID" in str(exc.details):
        return AuthError("Gemini rejected the API key.", command=SETUP)
    if exc.code == 429 and _for_today(exc):
        which = "free questions" if "FreeTier" in str(exc.details) else "questions"
        return ModelUnavailableError(
            f"Gemini's {which} for today are used up. Google counts from zero again at midnight "
            "in California."
        )
    if exc.code == 429 or exc.code >= 500:
        return ModelUnavailableError(f"{_too_much(exc)} Try again later.")
    return ModelUnavailableError(f"Gemini API error {exc.code}: {exc.message}")
