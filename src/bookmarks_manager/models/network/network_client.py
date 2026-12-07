import asyncio
import json
from datetime import datetime
import hashlib
from typing import Callable, Dict, List, Optional

import hmac
from nacl.public import PrivateKey, PublicKey, Box
from nacl.encoding import Base64Encoder
import secrets
import websockets

from bookmarks_manager.models.network.network_events import NetworkCallType
from lib.logger import logger
from lib.translations import _


class NetworkClient:
    """Client side of a connection to another instance's NetworkHandler.

    All coroutines must run on one event loop (NetworkTab uses a LoopThread).
    Once connected, a receive loop reads every message from the peer and
    hands bookmark messages to `on_bookmarks_received(bookmarks, call_type)`.
    If the connection drops and reconnecting fails, `on_connection_lost()`
    is called; an error message from the peer (e.g. a refused request) goes
    to `on_peer_error(message)`. All callbacks run on the client's loop
    thread.

    Wire format: each message is JSON `{"data": <NaCl Box ciphertext,
    base64>, "signature": <HMAC-SHA256 hex>}`; the plaintext is a JSON
    object with at least `type`, `data` and `session_token`.
    """

    def __init__(self,
                 on_bookmarks_received: Optional[Callable[[List[Dict], NetworkCallType], None]] = None,
                 on_connection_lost: Optional[Callable[[], None]] = None,
                 on_peer_error: Optional[Callable[[str], None]] = None):
        self.private_key = PrivateKey.generate()
        self.public_key = self.private_key.public_key
        self.websocket = None
        self.peer_key = None
        self.connected = False
        self.on_bookmarks_received = on_bookmarks_received
        self.on_connection_lost = on_connection_lost
        self.on_peer_error = on_peer_error
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5
        self.reconnect_delay = 5  # seconds
        self.ping_interval = 30  # seconds
        self._host: Optional[str] = None
        self._port: Optional[int] = None
        self._tasks: List[asyncio.Task] = []

        # Security settings
        self.session_token = secrets.token_hex(16)
        self.message_counter = 0
        self.max_message_size = 1024 * 1024  # 1MB
        self.connection_timeout = 10  # seconds
        self.message_timeout = 30  # seconds

    async def connect(self, host: str, port: int = 8765):
        """Connect to a remote BookmarkManager instance and exchange keys."""
        if self.connected:
            logger.warning(_("Already connected to a peer"), browser="NetworkClient")
            return

        try:
            self.websocket = await asyncio.wait_for(
                websockets.connect(f"ws://{host}:{port}", max_size=self.max_message_size),
                timeout=self.connection_timeout
            )

            try:
                await self.websocket.send(self.public_key.encode(Base64Encoder).decode())
                peer_public_key = await asyncio.wait_for(self.websocket.recv(), timeout=5.0)
                self.peer_key = PublicKey(peer_public_key.encode(), encoder=Base64Encoder)
            except asyncio.TimeoutError:
                logger.error(_("Key exchange timeout"), browser="NetworkClient")
                raise ConnectionError(_("Key exchange timeout"))

            self.connected = True
            self.reconnect_attempts = 0
            self._host, self._port = host, port
            logger.info(_("Connected to {0}:{1}").format(host, port), browser="NetworkClient")

            self._tasks = [
                asyncio.create_task(self._receive_loop()),
                asyncio.create_task(self._monitor_connection()),
            ]

        except Exception as e:
            logger.error(_("Failed to connect to {0}:{1}: {2}").format(host, port, e), browser="NetworkClient")
            await self._close_connection()
            raise

    async def _monitor_connection(self):
        """Ping the peer periodically, which keeps the handler from treating
        the connection as stale. A failed ping ends the monitor; the receive
        loop notices the closed connection and handles it."""
        while self.connected:
            await asyncio.sleep(self.ping_interval)
            try:
                await self._send_message({"type": "ping", "data": None})
            except Exception as e:
                logger.error(_("Connection monitoring error: {0}").format(e), browser="NetworkClient")
                break

    async def _receive_loop(self):
        """Read and dispatch messages until the connection closes."""
        websocket = self.websocket
        try:
            async for raw in websocket:
                try:
                    data = self._open_message(raw)
                except ValueError as e:
                    logger.error(_("Discarded a message from the peer: {0}").format(e), browser="NetworkClient")
                    continue
                self._dispatch(data)
        except websockets.exceptions.ConnectionClosed:
            pass
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(_("Connection error: {0}").format(e), browser="NetworkClient")

        # `connected` is still set only if we did not close the connection.
        if self.connected and websocket is self.websocket:
            await self._handle_connection_loss()

    def _dispatch(self, data: Dict):
        kind = data.get('type')
        if kind == 'bookmarks':
            try:
                call_type = NetworkCallType(data.get('call_type', NetworkCallType.SHARE_BOOKMARKS.value))
            except ValueError:
                logger.warning(_("Unexpected message type: {0}").format(data.get('call_type')),
                               browser="NetworkClient")
                return
            bookmarks = data.get('data')
            if not isinstance(bookmarks, list):
                logger.warning(_("Invalid message format"), browser="NetworkClient")
                return
            if self.on_bookmarks_received:
                self.on_bookmarks_received(bookmarks, call_type)
        elif kind == 'error':
            message = str(data.get('message', ''))
            logger.warning(_("The peer reported an error: {0}").format(message),
                           browser="NetworkClient")
            if self.on_peer_error:
                self.on_peer_error(message)
        else:
            logger.debug(f"Received {kind}", browser="NetworkClient")

    async def _handle_connection_loss(self):
        """Try to reconnect with exponential backoff; report the loss once
        all attempts have failed."""
        self.connected = False
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current:
                task.cancel()
        await self._close_websocket()
        while self.reconnect_attempts < self.max_reconnect_attempts:
            self.reconnect_attempts += 1
            delay = self.reconnect_delay * (2 ** (self.reconnect_attempts - 1))
            logger.info(_("Attempting to reconnect in {0} seconds...").format(delay), browser="NetworkClient")
            await asyncio.sleep(delay)
            try:
                await self.connect(self._host, self._port)
                return
            except Exception:
                continue  # connect() has logged it
        logger.error(_("Max reconnection attempts reached"), browser="NetworkClient")
        if self.on_connection_lost:
            self.on_connection_lost()

    async def _send_message(self, message: Dict):
        """Send an encrypted message with security headers."""
        if not self.connected:
            raise ConnectionError(_("Not connected to peer"))

        try:
            # Add security headers
            message['message_id'] = self.message_counter
            message['timestamp'] = datetime.now().isoformat()
            message['session_token'] = self.session_token

            message_str = json.dumps(message)
            await asyncio.wait_for(
                self.websocket.send(json.dumps({
                    'data': self._encrypt_message(message_str),
                    'signature': self._create_signature(message_str)
                })),
                timeout=self.message_timeout
            )

            self.message_counter += 1
            logger.debug(f"Message sent: {message['type']}", browser="NetworkClient")

        except Exception as e:
            logger.error(_("Failed to send message: {0}").format(e), browser="NetworkClient")
            raise

    def _open_message(self, raw) -> Dict:
        """Decrypt and check a message from the peer. Raises ValueError."""
        try:
            envelope = json.loads(raw)
            decrypted = self._decrypt_message(envelope['data'])
            signature = envelope['signature']
        except ValueError:
            raise
        except Exception:
            raise ValueError(_("Invalid message format"))
        if not self._verify_signature(decrypted, signature):
            raise ValueError(_("Invalid message signature"))
        data = json.loads(decrypted)
        if not isinstance(data, dict) or data.get('session_token') != self.session_token:
            raise ValueError(_("Invalid session token"))
        return data

    def _create_signature(self, message: str) -> str:
        """Create HMAC signature for a message."""
        return hmac.new(
            self.session_token.encode(),
            message.encode(),
            hashlib.sha256
        ).hexdigest()

    def _verify_signature(self, message: str, signature: str) -> bool:
        """Verify HMAC signature of a message."""
        expected = self._create_signature(message)
        return hmac.compare_digest(expected, str(signature))

    async def send_bookmarks(self, bookmarks: List[Dict],
                             call_type: NetworkCallType = NetworkCallType.SHARE_BOOKMARKS):
        """Send bookmarks (dicts from `to_dict()`) to the connected peer."""
        if not self.connected:
            raise ConnectionError(_("Not connected to peer"))
        try:
            await self._send_message({
                "type": "bookmarks",
                "call_type": call_type.value,
                "data": bookmarks
            })
        except Exception as e:
            logger.error(_("Failed to send bookmarks: {0}").format(e), browser="NetworkClient")
            raise

    async def request_bookmarks(self, call_type: NetworkCallType = NetworkCallType.SYNC_BOOKMARKS):
        """Ask the peer for its bookmarks. The answer arrives through
        `on_bookmarks_received` once the peer's user agrees; a refusal comes
        back as an error message, which is logged."""
        if not self.connected:
            raise ConnectionError(_("Not connected to peer"))
        await self._send_message({
            "type": "request_bookmarks",
            "data": {"call_type": call_type.value}
        })

    def _encrypt_message(self, message: str) -> str:
        """Encrypt a message for the peer; the result is base64 text."""
        if not self.peer_key:
            raise ValueError(_("No peer key available"))

        box = Box(self.private_key, self.peer_key)
        return box.encrypt(message.encode(), encoder=Base64Encoder).decode()

    def _decrypt_message(self, encrypted_message: str) -> str:
        """Decrypt base64 text from the peer."""
        if not self.peer_key:
            raise ValueError(_("No peer key available"))

        box = Box(self.private_key, self.peer_key)
        return box.decrypt(encrypted_message.encode(), encoder=Base64Encoder).decode()

    async def disconnect(self):
        """Disconnect from the peer."""
        await self._close_connection()

    async def _close_websocket(self):
        if self.websocket:
            try:
                await self.websocket.close()
            except Exception as e:
                logger.error(_("Error closing connection: {0}").format(e), browser="NetworkClient")
            finally:
                self.websocket = None
                self.peer_key = None

    async def _close_connection(self):
        """Close the connection and stop the receive and ping tasks."""
        self.connected = False
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current:
                task.cancel()
        self._tasks = []
        await self._close_websocket()

    async def cleanup(self):
        """Clean up resources."""
        await self._close_connection()
        # Clear sensitive data
        self.session_token = None
        self.message_counter = 0
