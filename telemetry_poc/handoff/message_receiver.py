#!/usr/bin/env python3

import argparse
import json
import socket


def main():
    parser = argparse.ArgumentParser(description="Receive routed demo messages.")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=14602)
    args = parser.parse_args()

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((args.host, args.port))
        print(f"Listening for routed demo messages on UDP {args.port}...", flush=True)
        try:
            while True:
                payload, _address = sock.recvfrom(65535)
                try:
                    message = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    print("Received invalid message payload", flush=True)
                    continue
                print("Message received: " + str(message.get("message", "")), flush=True)
                print("Route: " + " -> ".join(message.get("route", [])), flush=True)
        except KeyboardInterrupt:
            print("\nMessage receiver stopped.", flush=True)


if __name__ == "__main__":
    main()
