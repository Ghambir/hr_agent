"""In-memory pub/sub for live interview transcripts.

The candidate WebSocket pushes transcript segments as the browser recognises
them; anyone (recruiter) subscribed to that session's channel gets a copy.

This is deliberately in-memory and single-process. For a horizontal deploy
we'd swap the backend for Redis pub/sub — the interface here is designed so
that swap is a one-file change.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("hireagent.live")


@dataclass
class _Channel:
    # Every subscriber has their own queue so a slow watcher doesn't stall
    # the candidate's uploads.
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    history: list[dict[str, Any]] = field(default_factory=list)


class LiveBroadcast:
    """One channel per interview session.

    History is retained so a recruiter who opens Watch-Live mid-interview
    doesn't just see the *next* segment — they get everything so far.
    """

    def __init__(self) -> None:
        self._channels: dict[str, _Channel] = {}
        self._lock = asyncio.Lock()

    async def publish(
        self, session_id: str, event: dict[str, Any], *, transient: bool = False
    ) -> None:
        """Deliver an event to every subscriber of this session.

        `transient=True` skips history — used for WebRTC signalling (offer,
        answer, ICE) so a recruiter opening Watch-Live later doesn't replay
        stale handshake messages.
        """
        async with self._lock:
            channel = self._channels.setdefault(session_id, _Channel())
            if not transient:
                channel.history.append(event)
                # Cap history at 500 events; enough for a 15-minute interview but
                # prevents unbounded growth if something loops.
                if len(channel.history) > 500:
                    channel.history = channel.history[-500:]
            queues = list(channel.subscribers)
        for queue in queues:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning("dropping event for slow subscriber on %s", session_id)

    async def subscribe(self, session_id: str) -> tuple[list[dict[str, Any]], asyncio.Queue]:
        """Returns (history, queue) — replay past events, then live-follow the queue."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        async with self._lock:
            channel = self._channels.setdefault(session_id, _Channel())
            channel.subscribers.add(queue)
            history = list(channel.history)
        return history, queue

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue) -> None:
        async with self._lock:
            channel = self._channels.get(session_id)
            if channel is None:
                return
            channel.subscribers.discard(queue)
            # Keep the channel + history around for reconnects; a background
            # sweep could prune old ones, but sessions are short-lived.


broadcaster = LiveBroadcast()
