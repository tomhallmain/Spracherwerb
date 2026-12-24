import glob
import hashlib
import os
import queue
import threading
import time
from enum import Enum
from multiprocessing.connection import Client
from typing import Optional

from lib.app_info import AppInfo
from lib.logging_setup import get_logger
from lib.translations import _

logger = get_logger("teikr_client")

# Extensions polled for when waiting for a generated file to appear -- the
# server chooses the actual format, this client doesn't dictate it.
_IMAGE_EXTENSIONS = ("png", "jpg", "jpeg", "webp")

#: Name this application reports to Teikr. Shown there as the origin of any
#: run this client starts, in the progress label and the runs window.
CLIENT_NAME = AppInfo.APP_IDENTIFIER.lower()

#: Teikr bounds an id it receives to 64 characters; anything past that is
#: cut there rather than here, where it would go unnoticed.
MAX_CLIENT_ID_LEN = 64


class ImageGenerationType(Enum):
    REDO_PROMPT = "redo_prompt"
    TAKE_PROMPT = "take_prompt"
    CONTROL_NET = "control_net"
    IP_ADAPTER = "ip_adapter"
    RENOISER = "renoiser"
    IMG2IMG = "img2img"
    IMAGE_EDIT = "image_edit"
    LAST_SETTINGS = "last_settings"
    CANCEL = "cancel"
    REVERT_TO_SIMPLE_GEN = "revert_to_simple_gen"

    def __str__(self):
        return self.value

    def get_text(self):
        if self == ImageGenerationType.REDO_PROMPT:
            return _("Redo Prompt")
        elif self == ImageGenerationType.TAKE_PROMPT:
            return _("Take Prompt")
        elif self == ImageGenerationType.CONTROL_NET:
            return _("Control Net")
        elif self == ImageGenerationType.IP_ADAPTER:
            return _("IP Adapter")
        elif self == ImageGenerationType.RENOISER:
            return _("Renoiser")
        elif self == ImageGenerationType.IMG2IMG:
            return _("Image to Image")
        elif self == ImageGenerationType.IMAGE_EDIT:
            return _("Image Edit")
        elif self == ImageGenerationType.LAST_SETTINGS:
            return _("Last Settings")
        elif self == ImageGenerationType.CANCEL:
            return _("Cancel")
        elif self == ImageGenerationType.REVERT_TO_SIMPLE_GEN:
            return _("Revert to Simple Generation")
        raise Exception("Unhandled image generation type text: " + str(self))

    @staticmethod
    def get(name):
        if isinstance(name, ImageGenerationType):
            return name

        for key, value in ImageGenerationType.__members__.items():
            if value.name == name or value.value == name or value.get_text() == name:
                return value
        raise Exception(f"Not a valid image generation mode: {name}")

    @staticmethod
    def members():
        return [value.name for key, value in ImageGenerationType.__members__.items()]


def _default_client_id() -> str:
    """A name for this client that is stable across restarts.

    Teikr can only fall back to the peer host, and both ends of a loopback
    connection share one address -- so an id that is not sent is an origin that
    says nothing. Sending one is what makes that fallback irrelevant.

    The name is qualified by a digest of this install's root, so a second copy on the same
    machine reports something different while a restart of this one reports the
    same thing it did before. The PID is deliberately not part of it: a request
    staged by one session can be promoted in the next, and it should still be
    attributed to the same client when it is.
    """
    # The repo root, not this module's directory: it lives in extensions/, and
    # a digest of that would change meaning if the module were ever moved.
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    digest = hashlib.sha1(root.encode("utf-8", "replace")).hexdigest()[:8]
    return f"{CLIENT_NAME}-{digest}"[:MAX_CLIENT_ID_LEN]


class TeikrClient:
    COMMAND_CLOSE_SERVER = 'close server'
    COMMAND_CLOSE_CONNECTION = 'close connection'
    COMMAND_VALIDATE = 'validate'

    def __init__(self, host: str, port: int, password: str,
                 client_id: Optional[str] = None, debug: bool = False):
        self._host = host
        self._port = port
        self._password = password
        self._debug = debug
        # Resolved once per client rather than per message: it must not change
        # between the request that stages a run and the promotion that runs it.
        self._client_id = str(client_id or "").strip()[:MAX_CLIENT_ID_LEN] or _default_client_id()
        self._conn = None
        self._request_queue = queue.Queue()
        self._worker_thread = None
        self._shutdown = False
        self._worker_lock = threading.Lock()

    def start(self, max_retries: int = 1, retry_delay: float = 0.5) -> None:
        """Connect to the Teikr server, retrying on ConnectionRefusedError.

        Retries handle the case where the server is still starting up or is
        briefly unavailable after a crash.  Non-connection errors are raised
        immediately without retrying.
        """
        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                self._conn = Client(
                    (self._host, self._port),
                    authkey=str.encode(self._password),
                )
                logger.info("Started Teikr Client")
                return
            except ConnectionRefusedError as e:
                last_error = e
                if attempt < max_retries - 1:
                    logger.warning(
                        _("Teikr connection refused (attempt {0}/{1}), retrying in {2}s...").format(attempt + 1, max_retries, retry_delay)
                    )
                    time.sleep(retry_delay)
            except Exception as e:
                logger.error(_("Failed to connect to Teikr: {0}").format(e))
                raise
        logger.error(_("Failed to connect to Teikr after {0} attempts: {1}").format(max_retries, last_error))
        raise last_error

    def send(self, msg):
        # Attached here rather than at each command so no message can go out
        # anonymous, including any command added later. The server treats the
        # field as optional and sticky for the connection, but this client opens
        # a fresh connection per operation, so the first message of every one
        # has to carry it. A copy, so a caller's dict is not mutated behind it.
        if isinstance(msg, dict) and 'client_id' not in msg:
            msg = {**msg, 'client_id': self._client_id}
        if self._debug:
            logger.debug(f"Sending {msg} to Teikr")
        self._conn.send(msg)
        return self._conn.recv()

    def close(self):
        """Close the connection; a no-op when none is open.

        Error paths close and then reach a handler that closes again, so a
        second call must not fail. The socket is released even if the
        close-connection message cannot be sent.
        """
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            conn.send(TeikrClient.COMMAND_CLOSE_CONNECTION)
        except Exception as e:
            logger.error(_("Failed to close Teikr Client: {0}").format(e))
            raise
        finally:
            conn.close()
        logger.info("Closed Teikr Client")

    def validate_connection(self):
        try:
            resp = self.send(TeikrClient.COMMAND_VALIDATE)
            if resp != 'valid':
                raise Exception(f'Teikr connection failed validation: {resp}')
        except Exception as e:
            try:
                self.close()
            except Exception:
                pass  # close() logged it; the caller needs the validation error
            raise Exception(f'Failed to connect to Teikr: {e}')

    def is_reachable(self) -> bool:
        """Return True if the Teikr server is up and responds to a validate command.

        Opens a fresh connection, sends the validate command, and closes cleanly.
        Never raises; all failures return False.
        """
        client = TeikrClient(self._host, self._port, self._password, self._client_id, self._debug)
        try:
            client.start(max_retries=1)
            client.validate_connection()
            client.close()
            return True
        except Exception:
            return False

    def validate_image_for_type(self, _type, base_image):
        """Pre-flight validation before sending a run request.

        REDO_PROMPT normally extracts an existing prompt from *base_image*
        locally before sending it server-side. That extractor depends on
        image-classification machinery that wasn't carried over when this
        client was adapted from Weidr, so REDO_PROMPT isn't supported by
        this client -- every other type is a plain passthrough.
        """
        if _type == ImageGenerationType.REDO_PROMPT:
            raise NotImplementedError(
                "REDO_PROMPT is not supported by this client -- it requires "
                "an image-prompt extractor that isn't part of this project."
            )

    def _start_worker(self):
        """Start the worker thread that processes queued requests (lazy initialization)."""
        with self._worker_lock:
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._shutdown = False
                self._worker_thread = threading.Thread(target=self._process_queue, daemon=True)
                self._worker_thread.start()

    def _process_queue(self):
        """Worker thread that processes requests from the queue one at a time."""
        while not self._shutdown:
            try:
                # Get request from queue with timeout to allow checking shutdown flag
                request = self._request_queue.get(timeout=1.0)
                if request is None:  # Shutdown signal
                    break

                request_type, args, result_container, condition = request

                try:
                    if request_type == 'run':
                        result = self._run_internal(*args)
                        result_container['result'] = result
                    elif request_type == 'run_on_directory':
                        result = self._run_on_directory_internal(*args)
                        result_container['result'] = result
                except Exception as e:
                    result_container['exception'] = e

                result_container['done'] = True
                with condition:
                    condition.notify()

                self._request_queue.task_done()
            except queue.Empty:
                continue
            except Exception as e:
                logger.error(_("Error in worker thread: {0}").format(e))

    def _run_internal(
        self,
        _type,
        base_image,
        append=False,
        positive_prompt=None,
        negative_prompt=None,
        edit_suffix=None,
        target_dir=None,
        filename=None,
    ):
        """Internal method that performs the actual run operation.

        The server acknowledges and returns immediately -- it does not wait
        for generation to finish, so the response here is just "the request
        was accepted", not a path to a finished image. See generate_image()
        for fire-then-poll-for-the-file usage.
        """
        if not isinstance(_type, ImageGenerationType):
            raise TypeError(f'{_type} is not a valid ImageGenerationType')
        # Before start(), so a rejected request leaves no connection open.
        self.validate_image_for_type(_type, base_image)
        self.start()
        self.validate_connection()
        try:
            args = {'image': base_image, 'append': append}
            if positive_prompt is not None:
                args['positive_prompt'] = positive_prompt
            if negative_prompt is not None:
                args['negative_prompt'] = negative_prompt
            if edit_suffix is not None:
                args['edit_suffix'] = edit_suffix
            if target_dir is not None:
                args['target_dir'] = target_dir
            if filename is not None:
                args['filename'] = filename
            command  = {'command': 'run', 'type': _type.value, 'args': args}
            resp = self.send(command)
            if "error" in resp:
                self.close()
                raise Exception(f'Teikr failed to start run {_type} on file {base_image}\n{resp["error"]}: {resp["data"]}')
            logger.info(f"Teikr started run {_type} on file {base_image}")
            self.close()
            return resp['data'] if "data" in resp else None
        except Exception as e:
            try:
                self.close()
            except Exception as e2:
               pass
            raise Exception(f'Failed to start run on Teikr: {e}')

    def run(
        self,
        _type,
        base_image,
        append=False,
        positive_prompt=None,
        negative_prompt=None,
        edit_suffix=None,
        target_dir=None,
        filename=None,
    ):
        """Queue a run request and wait for the server to acknowledge it.

        Note this does not wait for generation itself to finish -- see
        generate_image() when a resulting file path is needed.
        """
        self._start_worker()  # Lazy initialization
        result_container = {'done': False, 'result': None, 'exception': None}
        condition = threading.Condition()
        self._request_queue.put(
            (
                'run',
                (_type, base_image, append, positive_prompt, negative_prompt,
                 edit_suffix, target_dir, filename),
                result_container,
                condition,
            )
        )

        # Wait for completion
        with condition:
            while not result_container['done']:
                condition.wait()

        if result_container['exception'] is not None:
            raise result_container['exception']

        return result_container['result']

    def generate_image(
        self,
        positive_prompt: str,
        target_dir: str,
        filename: str,
        negative_prompt: Optional[str] = None,
        timeout: float = 120.0,
        poll_interval: float = 1.0,
    ) -> Optional[str]:
        """Request a plain new-image generation and wait for the file to land on disk.

        The server acknowledges the request immediately and generates in the
        background (see run()), so this fires the request via
        REVERT_TO_SIMPLE_GEN (no base image / workflow override -- whatever
        model and settings are already active server-side) and then polls
        *target_dir* for a file named *filename* (any of _IMAGE_EXTENSIONS)
        to appear.

        Returns the found path, or None if the request failed or no matching
        file appeared within *timeout* seconds -- never raises, so callers
        can treat "no image" as a normal, gracefully-degraded outcome.
        """
        try:
            self.run(
                ImageGenerationType.REVERT_TO_SIMPLE_GEN,
                base_image=None,
                positive_prompt=positive_prompt,
                negative_prompt=negative_prompt,
                target_dir=target_dir,
                filename=filename,
            )
        except Exception as e:
            logger.warning(_("Teikr generate_image request failed: {0}").format(e))
            return None
        return self._wait_for_file(target_dir, filename, timeout, poll_interval)

    def _wait_for_file(
        self,
        target_dir: str,
        filename: str,
        timeout: float,
        poll_interval: float,
    ) -> Optional[str]:
        """Poll *target_dir* for a *filename*.<ext> to appear, up to *timeout* seconds."""
        deadline = time.time() + timeout
        patterns = [os.path.join(target_dir, f"{filename}.{ext}") for ext in _IMAGE_EXTENSIONS]
        while True:
            for pattern in patterns:
                matches = glob.glob(pattern)
                if matches:
                    return matches[0]
            if time.time() >= deadline:
                logger.warning(
                    _("Timed out after {0}s waiting for {1} in {2}").format(timeout, filename, target_dir))
                return None
            time.sleep(poll_interval)

    def _run_on_directory_internal(self, _type, directory_path, append=False):
        """Internal method that performs the actual run_on_directory operation."""
        if not isinstance(_type, ImageGenerationType):
            raise TypeError(f'{_type} is not a valid ImageGenerationType')
        self.start()
        try:
            # Skip image validation as requested - directly send command
            self.validate_connection()
            command = {'command': 'run', 'type': _type.value,
                      'args': {'image': directory_path, 'append': append}}
            resp = self.send(command)
            if "error" in resp:
                self.close()
                raise Exception(f'Teikr failed to start run {_type} on directory {directory_path}\n{resp["error"]}: {resp["data"]}')
            logger.info(f"Teikr started run {_type} on directory {directory_path}")
            self.close()
            return resp['data'] if "data" in resp else None
        except Exception as e:
            try:
                self.close()
            except Exception:
                pass
            raise Exception(f'Failed to start run on Teikr: {e}')

    def run_on_directory(self, _type, directory_path, append=False):
        """
        Run image generation on a directory path, skipping image validation.
        Queue the request and wait for it to complete.
        """
        self._start_worker()  # Lazy initialization
        result_container = {'done': False, 'result': None, 'exception': None}
        condition = threading.Condition()
        self._request_queue.put(('run_on_directory', (_type, directory_path, append), result_container, condition))

        # Wait for completion
        with condition:
            while not result_container['done']:
                condition.wait()

        if result_container['exception'] is not None:
            raise result_container['exception']

        return result_container['result']

    def run_batch(self, _type, requests: list[dict]) -> int:
        """Send all requests as a single blob; the server enqueues and acks immediately.

        *requests* is a list of args dicts (must include at least ``image``).
        All requests share the same generation type.
        Returns the number of items the server confirmed as queued.
        """
        if not requests:
            return 0
        if not isinstance(_type, ImageGenerationType):
            raise TypeError(f'{_type} is not a valid ImageGenerationType')
        self.start()
        try:
            self.validate_connection()
            batch = [
                {'type': _type.value, 'args': args}
                for args in requests
            ]
            resp = self.send({'command': 'run_batch', 'requests': batch})
            if 'error' in resp:
                raise Exception(
                    f'Teikr batch error: {resp["error"]}: {resp.get("data")}'
                )
            count = resp.get('count', len(requests))
            if self._debug:
                from collections import defaultdict
                by_image = defaultdict(list)
                for args in requests:
                    by_image[args.get('image', '?')].append(args.get('edit_suffix', ''))
                lines = "\n".join(
                    f"  {img}  [{', '.join(s for s in suffixes if s)}]"
                    for img, suffixes in by_image.items()
                )
                logger.info("Teikr queued %d %s request(s):\n%s", count, _type.value, lines)
            else:
                logger.info("Teikr queued %d batch generation request(s)", count)
            return count
        finally:
            self.close()

    def stop(self):
        """Stop the worker thread and close the connection."""
        self._shutdown = True
        self._request_queue.put(None)  # Signal shutdown
        if self._worker_thread is not None:
            self._worker_thread.join(timeout=2.0)
        if self._conn is not None:
            try:
                self._conn.send(TeikrClient.COMMAND_CLOSE_SERVER)
                self._conn.close()
            except Exception:
                pass
