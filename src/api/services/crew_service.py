import asyncio
import queue
from typing import Any, Dict

import litellm

from ..common.logger import logger


class CrewService:
    """Mediates between the websocket (asyncio) and the crew (background thread).

    - outbound: asyncio.Queue drained by the ws sender task. Any thread can push
      to it safely via send_outbound().
    - answer_queue: a plain thread-safe Queue the crew thread blocks on while
      waiting for the user's reply inside HumanInteractionTool.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop
        self.outbound: asyncio.Queue = asyncio.Queue()
        self.answer_queue: queue.Queue = queue.Queue()
        self.crew = None

    def set_crew(self, crew):
        self.crew = crew
        return self

    def send_outbound(self, msg: Dict[str, Any]) -> None:
        """Enqueue a websocket payload. Safe to call from any thread."""
        self._loop.call_soon_threadsafe(self.outbound.put_nowait, msg)

    def rebind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Rebind to the current event loop (e.g. on websocket reconnect)."""
        self._loop = loop

    def run_crew_process(self, message: str) -> None:
        """Entry point for the background crew thread."""
        if not self.crew:
            self.send_outbound({"type": "error", "message": "Crew not initialized"})
            return

        # Fresh answer queue per conversation so stale answers don't leak in.
        self.answer_queue = queue.Queue()

        try:
            result = self.crew.kickoff(inputs={"user_input": message})
            self.send_outbound({"type": "final_result", "result": str(result)})

        except litellm.RateLimitError as e:
            logger.warning(f"[CrewService] Rate Limit Hit: {e}")
            self.send_outbound({
                "type": "error",
                "message": "Rate limit exceeded. Please wait a moment before trying again.",
                "code": 429,
            })

        except litellm.AuthenticationError as e:
            logger.error(f"[CrewService] Auth Error: {e}")
            self.send_outbound({
                "type": "error",
                "message": "Authentication failed. Please check API keys.",
                "code": 401,
            })

        except Exception as e:
            error_str = str(e).lower()
            logger.error(f"[CrewService] {e}")

            if "quota exceeded" in error_str or "429" in error_str:
                msg = "Resource exhausted: You have reached your API quota limit."
            elif "invalid api key" in error_str or "401" in error_str:
                msg = "Invalid API key provided."
            elif "context_length_exceeded" in error_str:
                msg = "The request is too long for the model's context window."
            else:
                msg = "An unexpected error occurred within the Crew process."

            self.send_outbound({"type": "error", "message": msg})
