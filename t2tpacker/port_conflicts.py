import logging
import sys
from collections.abc import Callable
from ipaddress import ip_address
from urllib.parse import urlsplit

import psutil

from .config import Endpoint
from .terminal import loopback_peer_port


logger = logging.getLogger(__name__)
SocketAddress = tuple[str, int] | tuple[()]
SocketMatch = Callable[[str, SocketAddress, SocketAddress], bool]


def matches_listener(endpoint: Endpoint, status: str, address: SocketAddress) -> bool:
    if status != psutil.CONN_LISTEN or not address or address[1] != endpoint.port:
        return False
    target = ip_address(endpoint.host)
    listener = ip_address(address[0])
    return target.version == listener.version and (target == listener or target.is_unspecified or listener.is_unspecified)


def socket_pids(matches: SocketMatch) -> set[int | None]:
    if sys.platform != "darwin":
        return {
            conn.pid for conn in psutil.net_connections(kind="tcp")
            if matches(conn.status, conn.laddr, conn.raddr)
        }

    # A system-wide socket query requires root on macOS.
    pids: set[int | None] = set()
    for process in psutil.process_iter():
        try:
            if any(matches(conn.status, conn.laddr, conn.raddr) for conn in process.net_connections(kind="tcp")):
                pids.add(process.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return pids


def find_socket_owner(matches: SocketMatch) -> psutil.Process | None:
    try:
        pids = socket_pids(matches)
        if len(pids) != 1:
            return None
        (pid,) = pids
        current = psutil.Process()
        if pid is None or pid <= 1 or pid == current.pid or any(pid == parent.pid for parent in current.parents()):
            return None

        owner = psutil.Process(pid)
        owner.create_time()
        if owner.username() != current.username():
            return None
        if not any(matches(conn.status, conn.laddr, conn.raddr) for conn in owner.net_connections(kind="tcp")):
            return None
        return owner
    except (OSError, psutil.Error):
        return None


def find_listener(endpoint: Endpoint) -> psutil.Process | None:
    return find_socket_owner(lambda status, local, _: matches_listener(endpoint, status, local))


def find_connected_terminal(endpoint: Endpoint, peer_port: int) -> psutil.Process | None:
    host = urlsplit(endpoint.connect_url).hostname
    if loopback_peer_port((host, endpoint.port)) is None:
        return None

    def matches(status: str, local: SocketAddress, remote: SocketAddress) -> bool:
        return (
            status == psutil.CONN_ESTABLISHED
            and loopback_peer_port(local) == peer_port
            and remote == (host, endpoint.port)
        )

    owner = find_socket_owner(matches)
    if owner is not None:
        try:
            args = iter(owner.cmdline()[1:])
            for arg in args:
                if arg == "-m":
                    if next(args, None) in ("demo.terminal", "demo.downstream"):
                        return owner
                    break
                if arg not in ("-B", "-E", "-I", "-O", "-OO", "-P", "-s", "-S", "-u"):
                    break
        except (OSError, psutil.Error):
            return None
    return None


def offer_process_termination(
    description: str, find_owner: Callable[[], psutil.Process | None], report: Callable[[str], None],
) -> None:
    owner = find_owner()
    try:
        name = owner.name() if owner is not None else None
    except (OSError, psutil.Error):
        name = None
    if owner is None or name is None:
        report(f"无法确认{description}的本机进程，继续等待")
        return

    try:
        answer = input(f"{description}由进程 {name!r}（PID {owner.pid}）占用。是否终止该进程？[y/N] ")
    except EOFError:
        return
    if answer.strip().lower() not in ("y", "yes"):
        return

    # Process equality uses both PID and creation time. Check socket ownership again after confirmation.
    if find_owner() != owner:
        report(f"{description}的占用进程已变化，继续等待")
        return
    try:
        owner.terminate()
    except psutil.NoSuchProcess:
        return
    except (OSError, psutil.Error) as exc:
        report(f"无法终止进程 {owner.pid} · {exc}")
    else:
        report(f"已请求终止进程 {owner.pid}，正在重试")


def offer_port_release(endpoint: Endpoint) -> None:
    offer_process_termination(f"监听端口 {endpoint.bind}", lambda: find_listener(endpoint), logger.info)
