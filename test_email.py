"""Optional CLI check. The desktop app's Configure / test email button is simpler."""
import getpass
import os
import smtplib
import sys

import config
from email_alerts import send_test_email
from secret_store import (clean_app_password, load_into_environment,
                          save_password)

clean = load_into_environment()
print(f"SMTP server : {config.SMTP_HOST}:{config.SMTP_PORT}")
print(f"Login user  : {os.getenv('SMTP_USER', config.SMTP_USER)}")
print(f"Send to     : {os.getenv('ALERT_EMAIL', config.ALERT_EMAIL)}")

if clean:
    print("Password    : saved (not shown)")
else:
    print("\nNo password is saved yet. Create a Gmail App Password (16 letters) at")
    print("https://myaccount.google.com/apppasswords")
    clean = clean_app_password(getpass.getpass("Paste it here (it stays invisible), then Enter: "))
    if not clean:
        print("\nPROBLEM: a Gmail App Password is exactly 16 letters.")
        print("It is not your normal Gmail password.")
        sys.exit(1)

try:
    send_test_email(clean)
except smtplib.SMTPAuthenticationError:
    print("\nPROBLEM: Gmail refused this App Password.")
    print("Start the app and click Configure / test email to enter a new one.")
    sys.exit(1)
except Exception as e:
    print(f"\nPROBLEM: test email failed: {e}")
    sys.exit(1)

try:
    save_password(clean)
    print("\nPassword saved on this PC. It will not be asked again.")
except OSError as e:
    print(f"\nWARNING: the password could not be saved: {e}")

print("\nTest email sent. Check the inbox and the Spam folder.")
