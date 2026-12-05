"""WSGI entry point. Needed because the `app` package shadows app.py for `app:app`."""

from app import create_app

app = create_app()
