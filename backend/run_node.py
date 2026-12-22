"""Windows/Linux entrypoint for optional loopback services."""
import argparse
from pathlib import Path

from dotenv import load_dotenv
import uvicorn

SERVICES = {"knowledge": ("knowledge_node", 9115), "bridge": ("http_bridge", 8115)}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("service", choices=SERVICES)
    module, port = SERVICES[parser.parse_args().service]
    load_dotenv(Path(__file__).with_name(".env"))
    uvicorn.run(f"app.fusion.{module}:app", host="127.0.0.1", port=port, loop="asyncio:SelectorEventLoop")
