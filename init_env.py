"""Create the development .env once without overwriting existing credentials."""

from pathlib import Path
from secrets import token_hex


def main():
    root = Path(__file__).resolve().parent
    template = (root / ".env.example").read_text(encoding="utf-8")
    values = []
    for line in template.splitlines():
        if line in {"MYSQL_PASSWORD=", "MYSQL_ROOT_PASSWORD=", "DJANGO_SECRET_KEY="}:
            line += token_hex(32)
        values.append(line)
    try:
        with (root / ".env").open("x", encoding="utf-8") as output:
            output.write("\n".join(values) + "\n")
    except FileExistsError:
        print("Keeping existing .env")
    else:
        print("Created local .env")


if __name__ == "__main__":
    main()
