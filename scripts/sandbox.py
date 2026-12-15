"""Points the app's settings at a throw-away copy of the CSV data.

Used by eval_chat.py and chat_cli.py --sandbox. It must also override the storage
backend and the mail server: .env may select PostgreSQL and real email sending.
"""

import shutil
import tempfile
from pathlib import Path

from app.core.config import Settings


def use_sandbox(settings: Settings, prefix: str) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    shutil.copytree(settings.csv_data_path, tmp, dirs_exist_ok=True)
    settings.csv_data_dir = str(tmp)
    settings.data_backend = "csv"
    # Emails can only go to the local test inbox (Mailpit), and only to made-up addresses.
    settings.smtp_host, settings.smtp_port, settings.smtp_security = "localhost", 1025, "none"
    settings.smtp_username, settings.smtp_password = "", type(settings.smtp_password)("")
    settings.brevo_smtp_host = ""  # no fallback to real sending
    settings.email_allowed_domains = "example.com,example.org"
    return tmp
