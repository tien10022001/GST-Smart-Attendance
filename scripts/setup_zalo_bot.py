"""Script tự động lưu ZALO_BOT_TOKEN vào .env và gọi setWebhook tới bot-api.zaloplatforms.com."""

import sys

from app.core.config import settings
from app.services.zalo_client import set_zalo_bot_webhook


def main() -> None:
    if len(sys.argv) < 2:
        print("Cách dùng: python scripts/setup_zalo_bot.py <BOT_TOKEN>")
        sys.exit(1)

    bot_token = sys.argv[1].strip()
    env_text = open(".env", encoding="utf-8").read()
    if 'ZALO_BOT_TOKEN=""' in env_text:
        env_text = env_text.replace('ZALO_BOT_TOKEN=""', f'ZALO_BOT_TOKEN="{bot_token}"')
    elif "ZALO_BOT_TOKEN=" in env_text:
        import re

        env_text = re.sub(r'ZALO_BOT_TOKEN="[^"]*"', f'ZALO_BOT_TOKEN="{bot_token}"', env_text)
    else:
        env_text += f'\nZALO_BOT_TOKEN="{bot_token}"\n'
    open(".env", "w", encoding="utf-8").write(env_text)

    webhook_url = f"{settings.web_portal_base_url.rstrip('/')}/api/v1/zalo/webhook"
    secret = settings.zalo_bot_secret_token.strip() or "gst_zalo_secret_token_2026"
    print(f"Đang đăng ký Webhook: {webhook_url}")
    res = set_zalo_bot_webhook(bot_token=bot_token, webhook_url=webhook_url, secret_token=secret)
    print("Kết quả setWebhook:", res)


if __name__ == "__main__":
    main()
