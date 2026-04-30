from time import monotonic

import streamlit as st


def _store() -> dict:
    if "_mcp_cache" not in st.session_state:
        st.session_state["_mcp_cache"] = {}
    return st.session_state["_mcp_cache"]


def cache_get(key: str, ttl: float) -> str | None:
    store = _store()
    entry = store.get(key)
    if entry is not None:
        value, ts = entry
        if monotonic() - ts < ttl:
            return value
        del store[key]
    return None


def cache_set(key: str, value: str) -> None:
    _store()[key] = (value, monotonic())


def cache_invalidate(prefix: str) -> None:
    store = _store()
    for k in [k for k in store if k.startswith(prefix)]:
        del store[k]
