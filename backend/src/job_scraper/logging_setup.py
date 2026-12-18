import logging

FORMAT = "%(asctime)s %(levelname)-8s %(name)s | %(message)s"


def configure_logging() -> None:
    """Called once at startup (web/main.py lifespan), not at import, so tests and
    tools importing the package keep their own logging setup. Does nothing if the
    root logger already has handlers."""

    logging.basicConfig(level=logging.INFO, format=FORMAT, datefmt="%H:%M:%S")
