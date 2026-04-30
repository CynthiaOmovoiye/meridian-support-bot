from contextlib import contextmanager
from typing import Iterator

from langfuse import Langfuse

from src.config import Settings


def build_langfuse(settings: Settings) -> Langfuse | None:
    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        return None

    return Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
    )


@contextmanager
def trace_step(_langfuse: Langfuse | None, _name: str) -> Iterator[None]:
    # Placeholder wrapper so the app can run before Langfuse keys are configured.
    yield

