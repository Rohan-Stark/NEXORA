import uvicorn

from nexora_coordinator.core.config import load_settings


def main() -> None:
    settings = load_settings()
    uvicorn.run(
        "nexora_coordinator.main:create_app",
        factory=True,
        host=settings.http_host,
        port=settings.http_port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
