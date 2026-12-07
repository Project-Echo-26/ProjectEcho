#!/usr/bin/env python3

import argparse
import json
import select
import socket
import time

from pymavlink import mavutil


def parse_ports(value):
    try:
        ports = [int(part.strip()) for part in value.split(",") if part.strip()]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("ports must be comma-separated integers") from exc
    if not ports or any(port < 1 or port > 65535 for port in ports):
        raise argparse.ArgumentTypeError("ports must be in the range 1..65535")
    if len(set(ports)) != len(ports):
        raise argparse.ArgumentTypeError("input ports must be unique")
    return ports


def main():
    arg_parser = argparse.ArgumentParser(
        description="Forward MAVLink from separate UDP inputs with primary/backup monitoring."
    )
    arg_parser.add_argument("--input-ports", type=parse_ports,
                            default=parse_ports("14610,14620,14630"),
                            help="one UDP port per MAVProxy/SITL stream; default: 14610,14620,14630")
    arg_parser.add_argument("--receiver-host", default="127.0.0.1",
                            help="host running the telemetry receiver")
    arg_parser.add_argument("--receiver-port", type=int, default=14601,
                            help="UDP port used by the telemetry receiver")
    arg_parser.add_argument("--message-port", type=int, default=14640,
                            help="UDP port accepting demo messages from a sender")
    arg_parser.add_argument("--message-receiver-port", type=int, default=14602,
                            help="UDP port used by the routed-message receiver")
    arg_parser.add_argument("--primary", type=int, default=1,
                            help="primary relay system ID (default: 1)")
    arg_parser.add_argument("--backup", type=int, default=2,
                            help="backup relay system ID (default: 2)")
    arg_parser.add_argument("--timeout", type=float, default=8.0,
                            help="seconds without heartbeat before failover (default: 8)")
    arg_parser.add_argument("--status-interval", type=float, default=2.0,
                            help="seconds between status summaries (default: 2)")
    args = arg_parser.parse_args()

    if args.primary == args.backup:
        arg_parser.error("--primary and --backup must be different system IDs")
    if args.timeout <= 0 or args.status_interval <= 0:
        arg_parser.error("--timeout and --status-interval must be positive")
    if not 1 <= args.receiver_port <= 65535:
        arg_parser.error("--receiver-port must be in the range 1..65535")
    if not 1 <= args.message_port <= 65535 or not 1 <= args.message_receiver_port <= 65535:
        arg_parser.error("message ports must be in the range 1..65535")

    listeners = []
    parsers = {}
    for port in args.input_ports:
        listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("0.0.0.0", port))
        listeners.append(listener)
        parsers[listener] = mavutil.mavlink.MAVLink(None)

    forwarder = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    receiver_address = (args.receiver_host, args.receiver_port)
    message_listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    message_listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    message_listener.bind(("0.0.0.0", args.message_port))
    message_forwarder = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    message_receiver_address = (args.receiver_host, args.message_receiver_port)
    last_heartbeat = {}
    active_relay = None
    no_relay_reported = False
    first_relay_heartbeat = None
    startup_grace = 1.0
    last_status = time.monotonic()
    forwarded_datagrams = 0
    forwarded_bytes = 0

    print(f"Independent MAVLink inputs: {', '.join(map(str, args.input_ports))}", flush=True)
    print(f"Telemetry receiver: {args.receiver_host}:{args.receiver_port}", flush=True)
    print(f"Demo messages: UDP {args.message_port} -> "
          f"{args.receiver_host}:{args.message_receiver_port}", flush=True)
    print(f"Primary: System {args.primary}; backup: System {args.backup}; "
          f"heartbeat timeout: {args.timeout:.1f}s", flush=True)

    try:
        while True:
            readable, _, _ = select.select(listeners + [message_listener], [], [], 0.25)
            now = time.monotonic()
            packets = []
            demo_messages = []

            for listener in readable:
                packet, _source = listener.recvfrom(65535)
                if listener is message_listener:
                    try:
                        demo_messages.append(json.loads(packet.decode("utf-8")))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        print("Warning: ignoring invalid demo message", flush=True)
                    continue
                packets.append(packet)
                parser = parsers[listener]
                try:
                    messages = parser.parse_buffer(packet) or []
                except Exception as exc:
                    print(f"Warning: could not parse a datagram on "
                          f"port {listener.getsockname()[1]}: {exc}", flush=True)
                    messages = []

                for message in messages:
                    if message.get_type() != "HEARTBEAT":
                        continue
                    system_id = message.get_srcSystem()
                    last_heartbeat[system_id] = now
                    print(f"[System {system_id}] HEARTBEAT received on "
                          f"port {listener.getsockname()[1]}", flush=True)
                    if system_id in (args.primary, args.backup) and first_relay_heartbeat is None:
                        first_relay_heartbeat = now

            if active_relay is None and first_relay_heartbeat is not None:
                if now - first_relay_heartbeat >= startup_grace:
                    for candidate in (args.primary, args.backup):
                        seen = last_heartbeat.get(candidate)
                        if seen is not None and now - seen <= args.timeout:
                            active_relay = candidate
                            role = "primary" if candidate == args.primary else "backup"
                            print(f"ACTIVE RELAY: System {candidate} selected as {role}.",
                                  flush=True)
                            no_relay_reported = False
                            break

            if active_relay is not None:
                active_seen = last_heartbeat.get(active_relay)
                active_healthy = active_seen is not None and now - active_seen <= args.timeout
                if not active_healthy:
                    candidate = args.backup if active_relay == args.primary else args.primary
                    candidate_seen = last_heartbeat.get(candidate)
                    candidate_healthy = (
                        candidate_seen is not None and now - candidate_seen <= args.timeout
                    )
                    if candidate_healthy:
                        old_relay = active_relay
                        active_relay = candidate
                        print(f"HANDOFF: System {old_relay} is stale; "
                              f"System {candidate} is now active.", flush=True)
                        no_relay_reported = False
                    else:
                        active_relay = None
                        if not no_relay_reported:
                            print("NO ACTIVE RELAY: primary and backup heartbeats are stale.",
                                  flush=True)
                            no_relay_reported = True

            if active_relay is not None:
                for packet in packets:
                    forwarder.sendto(packet, receiver_address)
                    forwarded_datagrams += 1
                    forwarded_bytes += len(packet)
                for message in demo_messages:
                    routed = {
                        "source": str(message.get("source", "unknown")),
                        "destination": str(message.get("destination", "receiver")),
                        "message": str(message.get("message", "")),
                        "relay": active_relay,
                        "route": [str(message.get("source", "unknown")),
                                  f"System {active_relay}",
                                  str(message.get("destination", "receiver"))],
                    }
                    message_forwarder.sendto(
                        json.dumps(routed).encode("utf-8"), message_receiver_address
                    )
                    print("MESSAGE ROUTED: " + " -> ".join(routed["route"]), flush=True)
            elif demo_messages:
                print("MESSAGE DROPPED: no active relay.", flush=True)

            if now - last_status >= args.status_interval:
                health = []
                for system_id in (args.primary, args.backup):
                    seen = last_heartbeat.get(system_id)
                    healthy = seen is not None and now - seen <= args.timeout
                    state = "ONLINE" if healthy else "STALE/OFFLINE"
                    role = " (ACTIVE)" if healthy and system_id == active_relay else ""
                    health.append(f"System {system_id}: {state}{role}")
                print(" | ".join(health)
                      + f" | forwarded datagrams: {forwarded_datagrams}"
                      + f" ({forwarded_bytes} bytes)", flush=True)
                last_status = now

    except KeyboardInterrupt:
        print("\nHandoff manager stopped.", flush=True)
    finally:
        for listener in listeners:
            listener.close()
        message_listener.close()
        forwarder.close()
        message_forwarder.close()


if __name__ == "__main__":
    main()
