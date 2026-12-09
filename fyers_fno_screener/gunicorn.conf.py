"""Gunicorn worker lifecycle hooks for Oldpal F&O Scanner."""

def post_worker_init(worker):
    """Start the scanner only after the Gunicorn worker has initialized its app."""
    from app import start_background_scanner

    start_background_scanner()
