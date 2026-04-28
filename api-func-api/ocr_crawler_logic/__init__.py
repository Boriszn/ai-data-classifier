"""ocr_crawler_logic package

Contains crawler + OCR + Search Push API logic for Plan B.

Designed to be imported from function_app.py without touching the existing classifier logic.

Exports:
  - run_once(limit_files=...) : executes one crawl cycle
"""

from .runner import run_once  # noqa: F401
