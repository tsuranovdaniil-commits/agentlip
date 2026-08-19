"""Запуск службы браузерной автоматизации."""
import sys


def main(argv=None):
    argv = argv or sys.argv[1:]
    command = argv[0] if argv else "serve"

    if command == "serve":
        import uvicorn

        uvicorn.run("browser.api:app", host="0.0.0.0", port=8000, log_level="info")
        return 0

    print(f"Неизвестная команда: {command}. Доступно: serve", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
