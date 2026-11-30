import threading
import time

import pytest

from app.utils import pdf_renderer


def test_a_held_lock_fails_fast_instead_of_blocking_forever(monkeypatch):
    monkeypatch.setattr(pdf_renderer, "RENDER_LOCK_TIMEOUT_SECONDS", 0.2)
    pdf_renderer._RENDER_LOCK.acquire()
    try:
        start = time.monotonic()
        with pytest.raises(pdf_renderer.PdfRenderError, match="busy"):
            pdf_renderer.render_html_to_pdf("<html>x</html>")
        elapsed = time.monotonic() - start
        assert elapsed < 2  # bounded, not an indefinite wait
    finally:
        pdf_renderer._RENDER_LOCK.release()


def test_the_lock_is_released_even_when_rendering_raises(monkeypatch):
    monkeypatch.setattr(pdf_renderer, "RENDER_LOCK_TIMEOUT_SECONDS", 5)

    class _BoomPlaywright:
        def __enter__(self):
            raise RuntimeError("boom")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pdf_renderer, "sync_playwright", lambda: _BoomPlaywright())

    with pytest.raises(RuntimeError, match="boom"):
        pdf_renderer.render_html_to_pdf("<html>x</html>")

    # The lock must not still be held -- a second call should not block.
    acquired = pdf_renderer._RENDER_LOCK.acquire(timeout=1)
    assert acquired is True
    pdf_renderer._RENDER_LOCK.release()
