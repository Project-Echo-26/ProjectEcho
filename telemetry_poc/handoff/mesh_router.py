#!/usr/bin/env python3

import argparse
import heapq
import json
import select
import shlex
import socket
import sys


INITIAL_LINKS = {
    ("System 3", "System 2"): {"up": True, "cost": 1},
    ("System 2", "System 1"): {"up": True, "cost": 1},
    ("System 1", "Receiver"): {"up": True, "cost": 1},
    # This higher-cost shortcut becomes the alternate path if 2--1 fails.
    ("System 3", "System 1"): {"up": True, "cost": 3},
}


def edge_key(first, second):
    return tuple(sorted((first, second)))


def shortest_path(links, source, destination):
    queue = [(0, source, [source])]
    best = {source: 0}
    while queue:
        cost, node, path = heapq.heappop(queue)
        if node == destination:
            return path
        if cost != best.get(node):
            continue
        for (left, right), link in links.items():
            if not link["up"]:
                continue
            if left == node:
                neighbor = right
            elif right == node:
                neighbor = left
            else:
                continue
            next_cost = cost + link["cost"]
            if next_cost < best.get(neighbor, float("inf")):
                best[neighbor] = next_cost
                heapq.heappush(queue, (next_cost, neighbor, path + [neighbor]))
    return None


def show_links(links):
    for (left, right), link in sorted(links.items()):
        state = "UP" if link["up"] else "DOWN"
        print(f"{left} <-> {right}: {state} (cost {link['cost']})", flush=True)


def handle_command(line, links):
    try:
        words = shlex.split(line)
    except ValueError as exc:
        print(f"Invalid command: {exc}", flush=True)
        return True
    if not words:
        return True
    command = words[0].lower()
    if command in ("quit", "exit"):
        return False
    if command == "links" and len(words) == 1:
        show_links(links)
    elif command == "link" and len(words) == 4 and words[1].lower() in ("up", "down"):
        key = edge_key(words[2], words[3])
        if key not in links:
            print(f"No configured link between {words[2]} and {words[3]}.", flush=True)
        else:
            links[key]["up"] = words[1].lower() == "up"
            print(f"Link {key[0]} <-> {key[1]} is now "
                  f"{'UP' if links[key]['up'] else 'DOWN'}.", flush=True)
    else:
        print('Commands: links | link up "System 1" "System 2" | '
              'link down "System 1" "System 2" | quit', flush=True)
    return True


def main():
    parser = argparse.ArgumentParser(description="Run the three-node mesh message simulator.")
    parser.add_argument("--listen-port", type=int, default=14641,
                        help="UDP port accepting messages from message_sender.py")
    parser.add_argument("--receiver-host", default="127.0.0.1")
    parser.add_argument("--receiver-port", type=int, default=14602)
    args = parser.parse_args()

    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener.bind(("0.0.0.0", args.listen_port))
    forwarder = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver = (args.receiver_host, args.receiver_port)
    links = {edge_key(*edge): dict(value) for edge, value in INITIAL_LINKS.items()}

    print(f"Mesh simulator listening on UDP {args.listen_port}; receiver at "
          f"{args.receiver_host}:{args.receiver_port}", flush=True)
    print("Software link simulation; not radio or physical mesh emulation.", flush=True)
    show_links(links)
    print('Type links, link down "System 2" "System 1", link up "System 2" "System 1", or quit.',
          flush=True)

    running = True
    try:
        while running:
            readable, _, _ = select.select([listener, sys.stdin], [], [])
            if listener in readable:
                payload, _address = listener.recvfrom(65535)
                try:
                    message = json.loads(payload.decode("utf-8"))
                    source = str(message.get("source", "System 3"))
                    destination = str(message.get("destination", "Receiver"))
                    body = str(message.get("message", ""))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    print("Dropped invalid message payload.", flush=True)
                    continue

                path = shortest_path(links, source, destination)
                if path is None:
                    print(f"NO ROUTE: {source} cannot reach {destination}.", flush=True)
                    continue

                for current, next_node in zip(path, path[1:]):
                    print(f"HOP: {current} -> {next_node}", flush=True)
                print("ROUTE: " + " -> ".join(path), flush=True)
                outgoing = {
                    "source": source,
                    "destination": destination,
                    "message": body,
                    "route": path,
                }
                forwarder.sendto(json.dumps(outgoing).encode("utf-8"), receiver)

            if sys.stdin in readable:
                line = sys.stdin.readline()
                if not line:
                    break
                running = handle_command(line, links)
    except KeyboardInterrupt:
        print("\nMesh simulator stopped.", flush=True)
    finally:
        listener.close()
        forwarder.close()


if __name__ == "__main__":
    main()
