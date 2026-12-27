import getpass
from pathlib import Path

from instagrapi import Client


def persist_env(key: str, value: str) -> None:
    env_path = Path(__file__).resolve().parent / ".env"
    content = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    lines = [
        line
        for line in content.splitlines()
        if line and not line.startswith(f"{key}=")
    ]
    lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def main() -> None:
    username = input("Instagram username (without @): ").strip().lstrip("@")
    password = getpass.getpass("Instagram password: ")
    verification_code = input("2FA code (press Enter if not prompted): ").strip()

    client = Client()
    client.set_country("NG")
    client.set_timezone_offset(3600)
    client.set_locale("en_GB")
    client.delay_range = [2, 5]

    kwargs = {}
    if verification_code:
        kwargs["verification_code"] = verification_code

    client.login(username, password, **kwargs)

    session_path = Path(__file__).resolve().parent / f"{username}_session.json"
    client.dump_settings(str(session_path))
    persist_env("IG_SESSION_FILE", str(session_path))
    print(f"Session saved to {session_path}")
    print("Restart the app to load the new Instagram session.")


if __name__ == "__main__":
    main()
