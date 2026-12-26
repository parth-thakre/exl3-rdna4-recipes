"""Per-server ablation control. Only the generator event loop changes model state."""
import asyncio
import json
import os
import socket
import stat
import sys
import time
from functools import wraps


class Profile:
    def __init__(self, name, digest, enabled):
        self.name = name
        self.digest = digest
        self.enabled = enabled
        self.edits = []
        self.idle_since = 0

    def register(self, writer, transform):
        self.edits.append((writer, vars(writer).get("forward"), transform))

    def apply(self, enabled):
        # Restore the class method when no instance override existed. EXL3
        # checks for an instance forward when choosing fused residual kernels.
        for writer, previous, changed in self.edits:
            if enabled:
                writer.forward = changed
            elif previous is None:
                vars(writer).pop("forward", None)
            else:
                writer.forward = previous
        self.enabled = enabled

    def salt(self, tenant):
        return json.dumps(["rdna4", self.name, self.digest, self.enabled, tenant], separators=(",", ":"))

    def command(self, action, generator, sent=None):
        if action not in ("on", "off", "status"):
            return "invalid"
        if action != "status" and (action == "on") != self.enabled:
            # An engine step can hold the event loop during cold compilation.
            # Never commit a timed-out switch or one queued during a job.
            if sent is not None and (sent < self.idle_since or time.monotonic_ns() - sent > 3_000_000_000):
                return "busy"
            if generator.num_remaining_jobs():
                return "busy"
            self.apply(action == "on")
        return "on" if self.enabled else "off"


def bind(generator, profile):
    from exllamav3.generator.pagetable import cache_salt_hash

    enqueue = generator.enqueue

    def submit(job):
        # Generator.enqueue(list) recurses through the instance method.
        if not isinstance(job, list):
            job.cache_salt = profile.salt(job.cache_salt)
            job.salt_hash = cache_salt_hash(job.cache_salt)
            for seq in job.sequences:
                seq.salt_hash = job.salt_hash
        return enqueue(job)

    drained = generator.on_queue_drained

    def on_drained():
        try:
            return drained()
        finally:
            profile.idle_since = time.monotonic_ns()

    generator.on_queue_drained = on_drained
    generator.enqueue = submit


def bind_socket(sock, path):
    # A killed native server can leave a socket behind. Only remove a dead
    # socket owned by this user. Never unlink a live listener or a symlink.
    try:
        sock.bind(path)
    except OSError as error:
        import errno
        if error.errno != errno.EADDRINUSE:
            raise
        before = os.lstat(path)
        if not stat.S_ISSOCK(before.st_mode) or before.st_uid != os.getuid():
            raise
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(1)
            try:
                probe.connect(path)
            except ConnectionRefusedError:
                if os.path.samestat(before, os.lstat(path)):
                    os.unlink(path)
                    sock.bind(path)
                    return
            raise error


def install_control(path):
    from exllamav3.generator import AsyncGenerator

    init, close = AsyncGenerator.__init__, AsyncGenerator.close

    @wraps(init)
    def initialize(self, *args, **kwargs):
        init(self, *args, **kwargs)
        generator = self.generator
        profile = getattr(generator.model, "_rdna4_profile", None)
        if profile is None:
            raise ValueError("The selected model does not support this ablation profile")
        bind(generator, profile)

        async def respond(reader, writer):
            try:
                line = await asyncio.wait_for(reader.readline(), 3)
                sent, action = line.decode("ascii").split()
                # No await between the idle check and the swap. The same event
                # loop runs AsyncGenerator.enqueue and every generation step.
                result = profile.command(action, generator, int(sent))
                writer.write((result + "\n").encode())
                await writer.drain()
            except (TimeoutError, ValueError, ConnectionError):
                pass
            finally:
                writer.close()

        # Synchronous bind catches path and permissions errors before readiness.
        sock = socket.socket(socket.AF_UNIX)
        try:
            bind_socket(sock, path)
            self._control_stat = os.lstat(path)
            os.chmod(path, 0o600)
            sock.listen(4)
            self._control = asyncio.create_task(asyncio.start_unix_server(respond, sock=sock, limit=32))
        except BaseException:
            sock.close()
            raise
        print(f"RDNA4 live ablation ready ({profile.name}, {'on' if profile.enabled else 'off'})", flush=True)

    @wraps(close)
    async def shutdown(self):
        if hasattr(self, "_control"):
            server = await self._control
            server.close()
            await server.wait_closed()
            # Python 3.13+ already unlinks an owned UNIX socket on close.
            try:
                if os.path.samestat(self._control_stat, os.lstat(path)):
                    os.unlink(path)
            except FileNotFoundError:
                pass
        return await close(self)

    AsyncGenerator.__init__ = initialize
    AsyncGenerator.close = shutdown


def request(path, action):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(4)
        client.connect(path)
        client.sendall(f"{time.monotonic_ns()} {action}\n".encode())
        with client.makefile("r") as stream:
            return stream.readline(32).strip()


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("on", "off", "status"):
        sys.exit("Expected on, off or status")
    try:
        answer = request(os.environ["RDNA4_CONTROL"], sys.argv[1])
    except TimeoutError:
        sys.exit("busy")
    except (KeyError, OSError) as error:
        sys.exit(f"No live ablation server: {error}")
    if answer == "busy":
        sys.exit("busy")
    if answer not in ("on", "off"):
        sys.exit("Invalid ablation response")
    print(answer)
