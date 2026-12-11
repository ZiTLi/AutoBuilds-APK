#!/usr/bin/env python3
"""Make the TG_SESSION secret: log in to YOUR Telegram account and print the session.

RUN THIS ONLY ON YOUR OWN COMPUTER. The phone code and the two-step
verification password are typed here and go only to Telegram. The printed
string gives full access to the account (it skips 2FA): paste it straight
into GitHub -> Settings -> Secrets and variables -> Actions -> TG_SESSION and
never anywhere else. Nothing is written to disk.

    pip install telethon==1.46.0
    python scripts/telegram_login.py

To revoke: Telegram -> Settings -> Devices -> "AutoBuilds CI" -> Terminate.
"""
import sys


def main() -> int:
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        print(__doc__)
        return 0
    try:
        from telethon.sessions import StringSession
        from telethon.sync import TelegramClient
    except ImportError:
        print("Install Telethon first: pip install telethon==1.46.0")
        return 1
    print(__doc__)
    api_id = int(input("api_id (my.telegram.org -> API development tools): ").strip())
    api_hash = input("api_hash: ").strip()
    client = TelegramClient(StringSession(), api_id, api_hash, device_model="AutoBuilds CI")
    client.start()  # asks for the phone, the code and the 2FA password
    try:
        session = client.session.save()
        me = client.get_me()
    finally:
        client.disconnect()
    print(f"\nLogged in as {getattr(me, 'first_name', '')} (id {getattr(me, 'id', '?')}).")
    print("Secret TG_SESSION (copy the whole line, keep it private):\n")
    print(session)
    print("\nAlso add TG_API_ID and TG_API_HASH with the values you typed above.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
