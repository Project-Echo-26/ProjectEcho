#!/usr/bin/env python3

import argparse
import json
import socket


def main():
    parser = argparse.ArgumentParser(description="Send a demo message through the active relay.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=14640)
    parser.add_argument("--source", default="System 3")
    parser.add_argument("--destination", default="Receiver")
    parser.add_argument("--message", default="Hello from the simulated drone network")
    args = parser.parse_args()

    payload = json.dumps({
        "source": args.source,
        "destination": args.destination,
        "message": args.message,
    }).encode("utf-8")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.sendto(payload, (args.host, args.port))
    print(f"Sent demo message: {args.source} -> {args.destination}")


if __name__ == "__main__":
    main()
