from __future__ import annotations

import time


class CharacterStateManager:
    """Thin bridge between app logic and the active character view."""

    def __init__(self, view) -> None:
        self.view = view
        self._activity_state = "idle"
        self._emotion = "neutral"
        self._expression = "neutral"
        self._expression_until = 0.0

    def set_state(self, state: str, **kwargs) -> None:
        normalized = str(state or "idle").strip().lower()
        duration_ms = int(kwargs.get("duration", kwargs.get("duration_ms", 2600)) or 2600)
        now = time.monotonic()

        if normalized == "emotion":
            emotion = str(kwargs.get("emotion", "neutral")).strip().lower() or "neutral"
            if now < self._expression_until:
                self._apply_state()
                return
            self._emotion = emotion
        elif normalized in {"idle", "thinking", "speaking", "listening"}:
            self._activity_state = normalized
            if normalized == "thinking" and now >= self._expression_until:
                self._expression = "thinking"
            elif normalized == "idle" and now >= self._expression_until:
                self._expression = "neutral"
        elif normalized in {"happy", "success", "done", "complete", "completed"}:
            self._expression = "happy"
            self._expression_until = now + max(0.6, duration_ms / 1000)
        elif normalized in {"smile", "pleased"}:
            self._expression = "smile"
            self._expression_until = now + max(0.6, duration_ms / 1000)
        elif normalized in {"sad", "error", "failed", "failure", "not_found", "empty"}:
            self._expression = "sad"
            self._expression_until = now + max(0.6, duration_ms / 1000)
        else:
            self._activity_state = "idle"
        self._apply_state()

    def update_mouth(self, value: float) -> None:
        self.view.update_mouth(value)

    def _apply_state(self) -> None:
        now = time.monotonic()
        expression = self._expression if now < self._expression_until else "neutral"
        if self._activity_state == "thinking" and expression == "neutral":
            expression = "thinking"
        elif expression == "neutral" and self._emotion != "neutral":
            expression = self._emotion

        if self._activity_state in {"speaking", "listening", "thinking"}:
            self.view.update_state(self._activity_state, expression=expression)
            return
        if expression != "neutral":
            self.view.update_state("emotion", emotion=expression, expression=expression)
            return
        self.view.update_state("idle")
