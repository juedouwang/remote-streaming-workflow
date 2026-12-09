"""
02_v6_punch_test.py - 双向固定端口 IPv6 UDP 打洞连通性与真实 RTT 实测工具（无需管理员权限）

用法示例（在两端电脑上几乎同时运行，分别填入对方的公网 IPv6）：
  主机端: python 02_v6_punch_test.py --peer <客户端公网IPv6> --port 51820 --duration 60
  客户端: python 02_v6_punch_test.py --peer <主机公网IPv6>   --port 51820 --duration 15
"""

import argparse
import socket
import time


def main():
    parser = argparse.ArgumentParser(description="Bidirectional fixed-port IPv6 UDP hole-punch & RTT test")
    parser.add_argument("--peer", required=True, help="Peer global IPv6 address (without brackets)")
    parser.add_argument("--port", type=int, default=51820, help="Fixed UDP port on both ends (default: 51820)")
    parser.add_argument("--duration", type=float, default=30.0, help="Run duration in seconds (default: 30)")
    args = parser.parse_args()

    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("::", args.port))
    sock.settimeout(0.5)

    dst = (args.peer, args.port)
    print(f"Listening on [::]:{args.port}, punching to [{args.peer}]:{args.port} for {args.duration:.0f}s...", flush=True)

    end_at = time.time() + args.duration
    rtts = []
    seq = 0

    try:
        while time.time() < end_at:
            seq += 1
            payload = f"PING:{seq}:{time.perf_counter():.6f}".encode("ascii")
            try:
                sock.sendto(payload, dst)
            except OSError as exc:
                print(f"send error: {exc}", flush=True)

            wait_until = time.time() + 0.5
            while time.time() < wait_until:
                try:
                    data, addr = sock.recvfrom(1024)
                    msg = data.decode("utf-8", "ignore")
                    if msg.startswith("PING:"):
                        sock.sendto(("PONG:" + msg[5:]).encode("ascii"), addr)
                        print(f"RECV {msg} from [{addr[0]}]:{addr[1]} -> echoed PONG", flush=True)
                    elif msg.startswith("PONG:"):
                        parts = msg.split(":")
                        if len(parts) >= 3:
                            rtt_ms = (time.perf_counter() - float(parts[2])) * 1000.0
                            rtts.append(rtt_ms)
                            print(f"IPv6 P2P OK! RTT = {rtt_ms:.2f} ms (from [{addr[0]}]:{addr[1]})", flush=True)
                except socket.timeout:
                    break
    finally:
        sock.close()

    if rtts:
        print(
            f"\nSummary: {len(rtts)} PONGs | min={min(rtts):.2f} ms | avg={sum(rtts)/len(rtts):.2f} ms | max={max(rtts):.2f} ms"
        )
    else:
        print("\nSummary: 0 PONGs received (check peer IPv6 address or run both ends simultaneously).")


if __name__ == "__main__":
    main()
