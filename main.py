"""Vercel WSGI entry point for the SiRaJa Flask application."""

from app import create_app

app = create_app()
