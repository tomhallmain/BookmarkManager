import asyncio
import concurrent.futures
from collections import defaultdict
from datetime import datetime, timedelta
import hmac
import hashlib
import json
import socket
import threading
from typing import Any, Callable, Dict, List, Optional

from nacl.public import PrivateKey, PublicKey, Box
from nacl.encoding import Base64Encoder
import secrets
import websockets
from zeroconf import ServiceInfo, Zeroconf

from lib.logger import logger
from lib.translations import _
from bookmarks_manager.models.network.network_events import (ServiceDiscoveredEvent, ConnectionStatusEvent,
                                           NetworkCallType)

# Called on the handler's loop thread with (call type, peer address); the
# future resolves to the bookmark dicts to send, or None to refuse.
BookmarkProvider = Callable[[NetworkCallType, str], concurrent.futures.Future]
# How long a peer's request may wait for the local user to answer.
REQUEST_TIMEOUT = 120  # seconds


class NetworkHandler:
    """Server side: accepts connections from other instances' NetworkClient.

    `start()` serves until `stop()`; both must run on the same event loop
    (MainWindow uses a LoopThread). Shared bookmarks go to the handlers
    added with `add_bookmarks_received_handler`; bookmark requests are
    answered through `bookmark_provider`, and refused if it is not set.
    """

    def __init__(self, port: int = 8765, host: str = "0.0.0.0"):
        self.port = port
        self.host = host
        self.private_key = PrivateKey.generate()
        self.public_key = self.private_key.public_key
        self.connections: Dict[str, Any] = {}
        self.peer_keys: Dict[str, PublicKey] = {}
        self.connection_states: Dict[str, Dict] = {}  # address -> state info
        self.zeroconf = Zeroconf()
        self.service_info = None
        
        # Event handlers
        self._service_discovered_handlers: List[Callable[[ServiceDiscoveredEvent], None]] = []
        self._connection_status_handlers: List[Callable[[ConnectionStatusEvent], None]] = []
        self._bookmarks_received_handlers: List[Callable[[List[Dict], NetworkCallType, str], None]] = []
        self.bookmark_provider: Optional[BookmarkProvider] = None
        
        # Security settings
        self.max_connections = 10  # Maximum concurrent connections
        self.rate_limit = 100  # Messages per minute
        self.max_message_size = 1024 * 1024  # 1MB max message size
        self.connection_attempts: Dict[str, Dict] = defaultdict(lambda: {
            'count': 0,
            'first_attempt': None,
            'last_attempt': None
        })
        self.blacklist: Dict[str, datetime] = {}  # IP -> unblock time
        self.blacklist_duration = timedelta(minutes=30)
        
        self._setup_service_discovery()
        self._cleanup_tasks = []
        self._is_running = False
        self._stop_event: Optional[asyncio.Event] = None
        self._cleaned_up = False
        # Set while the websocket server is listening; other threads can wait on it.
        self.serving = threading.Event()

    def add_service_discovered_handler(self, handler: Callable[[ServiceDiscoveredEvent], None]):
        """Add a handler for service discovery events"""
        self._service_discovered_handlers.append(handler)

    def add_connection_status_handler(self, handler: Callable[[ConnectionStatusEvent], None]):
        """Add a handler for connection status events"""
        self._connection_status_handlers.append(handler)

    def add_bookmarks_received_handler(self, handler: Callable[[List[Dict], NetworkCallType, str], None]):
        """Add a handler for bookmarks a peer shares: (bookmark dicts, call
        type, peer address). Runs on the handler's loop thread."""
        self._bookmarks_received_handlers.append(handler)

    def _notify_bookmarks_received(self, bookmarks: List[Dict], call_type: NetworkCallType, address: str):
        for handler in self._bookmarks_received_handlers:
            try:
                handler(bookmarks, call_type, address)
            except Exception as e:
                logger.error(_("Error in bookmarks received handler: {0}").format(e), browser="NetworkHandler")

    def _notify_service_discovered(self, event: ServiceDiscoveredEvent):
        """Notify all registered handlers of a service discovery event"""
        for handler in self._service_discovered_handlers:
            try:
                handler(event)
            except Exception as e:
                logger.error(_("Error in service discovery handler: {0}").format(e), browser="NetworkHandler")

    def _notify_connection_status(self, event: ConnectionStatusEvent):
        """Notify all registered handlers of a connection status event"""
        for handler in self._connection_status_handlers:
            try:
                handler(event)
            except Exception as e:
                logger.error(_("Error in connection status handler: {0}").format(e), browser="NetworkHandler")

    async def start(self):
        """Serve until `stop()`. If the server cannot start, the background
        tasks are stopped again and the error is raised."""
        if self._is_running:
            return
        
        self._is_running = True
        self._stop_event = asyncio.Event()
        self._start_cleanup_tasks()
        try:
            await self.start_server()
        except BaseException:
            self._is_running = False
            await self._stop_cleanup_tasks()
            raise

    def _start_cleanup_tasks(self):
        """Start background cleanup tasks."""
        loop = asyncio.get_event_loop()
        self._cleanup_tasks = [
            loop.create_task(self._cleanup_stale_connections()),
            loop.create_task(self._cleanup_security_data())
        ]

    async def _cleanup_stale_connections(self):
        """Periodically clean up stale connections."""
        while self._is_running:
            try:
                now = datetime.now()
                stale_threshold = timedelta(minutes=5)
                
                for address in list(self.connections.keys()):
                    state = self.connection_states.get(address, {})
                    last_message = state.get('last_message')
                    
                    if last_message and (now - last_message) > stale_threshold:
                        logger.info(_("Cleaning up stale connection: {0}").format(address), browser="NetworkHandler")
                        await self._close_connection(address)
                
                await asyncio.sleep(60)  # Check every minute
            except Exception as e:
                logger.error(_("Error in cleanup task: {0}").format(e), browser="NetworkHandler")
                await asyncio.sleep(60)

    async def _cleanup_security_data(self):
        """Clean up security-related data."""
        while self._is_running:
            try:
                now = datetime.now()
                # Clean up old connection attempts
                for address in list(self.connection_attempts.keys()):
                    last = self.connection_attempts[address]['last_attempt']
                    if last is None or (now - last) > timedelta(hours=1):
                        del self.connection_attempts[address]
                
                await asyncio.sleep(300)  # Check every 5 minutes
            except Exception as e:
                logger.error(_("Error in security cleanup task: {0}").format(e), browser="NetworkHandler")
                await asyncio.sleep(60)

    async def _stop_cleanup_tasks(self):
        for task in self._cleanup_tasks:
            task.cancel()
        await asyncio.gather(*self._cleanup_tasks, return_exceptions=True)
        self._cleanup_tasks = []

    async def stop(self):
        """Stop serving, close all connections and unregister the service.
        Must run on the loop `start()` runs on. Safe to call more than once,
        and when `start()` failed or never ran."""
        if self._is_running:
            self._is_running = False
            if self._stop_event is not None:
                self._stop_event.set()
            await self._stop_cleanup_tasks()
            for address in list(self.connections.keys()):
                await self._close_connection(address)
        self.cleanup()

    def _setup_service_discovery(self):
        """Set up Zeroconf service discovery for the application."""
        try:
            desc = {'version': '1.0', 'public_key': self.public_key.encode(Base64Encoder).decode()}
            self.service_info = ServiceInfo(
                "_bookmarkmanager._tcp.local.",
                "BookmarkManager._bookmarkmanager._tcp.local.",
                addresses=[socket.inet_aton(socket.gethostbyname(socket.gethostname()))],
                port=self.port,
                properties=desc,
            )
            self.zeroconf.register_service(self.service_info)
            logger.info(_("Service discovery setup complete"), browser="NetworkHandler")
        except Exception as e:
            logger.error(_("Failed to setup service discovery: {0}").format(e), browser="NetworkHandler")
            raise

    async def start_server(self):
        """Start the WebSocket server with enhanced security."""
        try:
            async with websockets.serve(
                self._handle_connection,
                self.host,
                self.port,
                ping_interval=30,
                ping_timeout=10,
                close_timeout=10,
                max_size=self.max_message_size,
                max_queue=32
            ):
                logger.info(_("WebSocket server started on port {0}").format(self.port), browser="NetworkHandler")
                self.serving.set()
                await self._stop_event.wait()
            logger.info(_("WebSocket server stopped"), browser="NetworkHandler")
        except Exception as e:
            logger.error(_("WebSocket server error: {0}").format(e), browser="NetworkHandler")
            raise
        finally:
            self.serving.clear()

    async def _handle_connection(self, websocket, path=None):
        # websockets passes `path` only in releases before 10.1 (legacy API);
        # later ones call the handler with the connection alone.
        """Handle incoming WebSocket connections with security checks."""
        address = websocket.remote_address[0]
        
        # Security checks
        if self._is_blacklisted(address):
            logger.warning(_("Rejected connection from blacklisted address: {0}").format(address), browser="NetworkHandler")
            await websocket.close(4001, "Connection rejected")
            return
        
        if not self._check_connection_attempts(address):
            await websocket.close(4002, "Too many connection attempts")
            return
        
        if len(self.connections) >= self.max_connections:
            logger.warning(_("Rejected connection: maximum connections reached"), browser="NetworkHandler")
            await websocket.close(4003, "Server at capacity")
            return
        
        try:
            # Exchange public keys with timeout
            try:
                peer_public_key = await asyncio.wait_for(websocket.recv(), timeout=10.0)
                peer_key = PublicKey(peer_public_key.encode(), encoder=Base64Encoder)
            except asyncio.TimeoutError:
                logger.warning(_("Key exchange timeout from {0}").format(address), browser="NetworkHandler")
                await websocket.close(4004, "Key exchange timeout")
                return
            
            # Send our public key
            await websocket.send(self.public_key.encode(Base64Encoder).decode())
            
            # Store the connection
            self.connections[address] = websocket
            self.peer_keys[address] = peer_key
            self.connection_states[address] = {
                'connected': True,
                'last_connected': datetime.now(),
                'last_message': datetime.now(),
                'message_count': 0,
                'rate_limit_reset': datetime.now(),
                'session_token': secrets.token_hex(16)
            }
            
            logger.info(_("New connection from {0}").format(address), browser="NetworkHandler")
            
            # Handle messages
            async for message in websocket:
                try:
                    if not self._check_rate_limit(address):
                        await websocket.close(4005, "Rate limit exceeded")
                        break
                    
                    if not self._check_message_size(address, len(message)):
                        await websocket.close(4006, "Message size limit exceeded")
                        break
                    
                    await self._handle_message(websocket, message)
                except Exception as e:
                    logger.error(_("Error handling message from {0}: {1}").format(address, e), browser="NetworkHandler")
                    break
                
        except websockets.exceptions.ConnectionClosed:
            logger.info(_("Connection closed by {0}").format(address), browser="NetworkHandler")
        except Exception as e:
            logger.error(_("Connection error with {0}: {1}").format(address, e), browser="NetworkHandler")
        finally:
            await self._close_connection(address, websocket)

    async def _close_connection(self, address: str, websocket=None):
        """Close the connection from `address` and forget its state. With
        `websocket`, only if that is still the stored connection: after a
        reconnect from the same address, the old connection's cleanup must
        not close the new one.

        The state is removed before awaiting close(): while it waits, the
        connection's own handler can end and call this again."""
        current = self.connections.get(address)
        if current is None or (websocket is not None and current is not websocket):
            if websocket is not None:
                try:
                    await websocket.close()
                except Exception:
                    pass
            return
        del self.connections[address]
        self.peer_keys.pop(address, None)
        self.connection_states.pop(address, None)
        try:
            await current.close()
        except Exception as e:
            logger.error(_("Error closing connection to {0}: {1}").format(address, e), browser="NetworkHandler")
        logger.info(_("Connection to {0} closed and cleaned up").format(address), browser="NetworkHandler")

    def _validate_message(self, data: Dict) -> bool:
        """Validate incoming message structure."""
        required_fields = {'type', 'data'}
        return all(field in data for field in required_fields)

    async def _handle_message(self, websocket, message: str):
        """Handle incoming messages with validation."""
        try:
            # Parse the message format
            message_data = json.loads(message)
            encrypted = message_data.get('data')
            signature = message_data.get('signature')
            
            if not encrypted or not signature:
                raise ValueError(_("Invalid message format"))
            
            # Decrypt the message
            decrypted = self._decrypt_message(encrypted, websocket.remote_address[0])
            data = json.loads(decrypted)
            
            if not self._validate_message(data):
                raise ValueError(_("Invalid message structure"))
            
            # Update last message timestamp
            self.connection_states[websocket.remote_address[0]]['last_message'] = datetime.now()
            
            # Handle different message types
            if data['type'] == 'ping':
                response = {
                    "type": "pong",
                    "timestamp": datetime.now().isoformat(),
                    "session_token": data.get('session_token', '')
                }
            elif data['type'] == 'bookmarks':
                response = self._receive_bookmarks(data, websocket.remote_address[0])
            elif data['type'] == 'request_bookmarks':
                response = await self._answer_bookmark_request(data, websocket.remote_address[0])
            else:
                response = {
                    "type": "error",
                    "message": "Unknown message type",
                    "session_token": data.get('session_token', '')
                }
            
            # Create and sign the response
            response_str = json.dumps(response)
            signature = hmac.new(
                data.get('session_token', '').encode(),
                response_str.encode(),
                hashlib.sha256
            ).hexdigest()
            
            # Encrypt and send the response
            encrypted_response = self._encrypt_message(response_str, websocket.remote_address[0])
            await websocket.send(json.dumps({
                'data': encrypted_response,
                'signature': signature
            }))
            
        except json.JSONDecodeError:
            logger.error(_("Invalid JSON message"), browser="NetworkHandler")
            await websocket.close(4007, "Invalid message format")
        except Exception as e:
            logger.error(_("Error processing message: {0}").format(e), browser="NetworkHandler")
            # The close reason is protocol text: fixed, so it stays within the
            # 123 bytes a close frame allows whatever the locale.
            await websocket.close(4008, "Error processing message")

    def _receive_bookmarks(self, data: Dict, address: str) -> Dict:
        token = data.get('session_token', '')
        bookmarks = data.get('data')
        try:
            call_type = NetworkCallType(data.get('call_type', NetworkCallType.SHARE_BOOKMARKS.value))
        except ValueError:
            call_type = None
        if call_type is None or not isinstance(bookmarks, list):
            return {"type": "error", "message": "Invalid bookmarks message", "session_token": token}
        logger.info(_("Received {0} bookmarks from {1}").format(len(bookmarks), address),
                    browser="NetworkHandler")
        self._notify_bookmarks_received(bookmarks, call_type, address)
        return {"type": "ack", "status": "received", "session_token": token}

    async def _answer_bookmark_request(self, data: Dict, address: str) -> Dict:
        """Ask `bookmark_provider` (the local user) for bookmarks to send."""
        token = data.get('session_token', '')
        refused = {"type": "error", "message": "Bookmark request refused", "session_token": token}
        request = data.get('data') if isinstance(data.get('data'), dict) else {}
        try:
            call_type = NetworkCallType(request.get('call_type', NetworkCallType.SYNC_BOOKMARKS.value))
        except ValueError:
            return refused
        if self.bookmark_provider is None:
            return refused
        try:
            bookmarks = await asyncio.wait_for(
                asyncio.wrap_future(self.bookmark_provider(call_type, address)),
                timeout=REQUEST_TIMEOUT)
        except Exception as e:
            logger.warning(_("Bookmark request from {0} failed: {1}").format(address, e),
                           browser="NetworkHandler")
            return refused
        if bookmarks is None:
            logger.info(_("Bookmark request from {0} refused").format(address), browser="NetworkHandler")
            return refused
        logger.info(_("Sent {0} bookmarks to {1}").format(len(bookmarks), address), browser="NetworkHandler")
        return {"type": "bookmarks", "call_type": call_type.value, "data": bookmarks,
                "session_token": token}

    async def send_message(self, peer_address: str, message: str):
        """Send an encrypted message to a peer with error handling."""
        if peer_address not in self.connections:
            raise ValueError(_("No connection to peer"))
        
        try:
            encrypted = self._encrypt_message(message, peer_address)
            await self.connections[peer_address].send(encrypted)
            self.connection_states[peer_address]['last_message'] = datetime.now()
        except Exception as e:
            logger.error(_("Failed to send message to {0}: {1}").format(peer_address, e), browser="NetworkHandler")
            raise

    def cleanup(self):
        """Unregister the zeroconf service and close zeroconf. Connections are
        closed by `stop()`. Runs once; later calls do nothing."""
        if self._cleaned_up:
            return
        self._cleaned_up = True
        if self.service_info:
            try:
                self.zeroconf.unregister_service(self.service_info)
            except Exception as e:
                logger.error(_("Error unregistering service: {0}").format(e), browser="NetworkHandler")
        self.zeroconf.close()
        logger.info(_("Network handler cleaned up"), browser="NetworkHandler")

    def _encrypt_message(self, message: str, peer_address: str) -> str:
        """Encrypt a message for a specific peer."""
        if peer_address not in self.peer_keys:
            raise ValueError(_("No public key available for peer"))
        
        box = Box(self.private_key, self.peer_keys[peer_address])
        return box.encrypt(message.encode(), encoder=Base64Encoder).decode()

    def _decrypt_message(self, encrypted_message: str, peer_address: str) -> str:
        """Decrypt a message from a specific peer."""
        if peer_address not in self.peer_keys:
            raise ValueError(_("No public key available for peer"))
        
        box = Box(self.private_key, self.peer_keys[peer_address])
        return box.decrypt(encrypted_message.encode(), encoder=Base64Encoder).decode()

    def _is_blacklisted(self, address: str) -> bool:
        """Check if an address is blacklisted."""
        if address in self.blacklist:
            if datetime.now() < self.blacklist[address]:
                return True
            else:
                del self.blacklist[address]
        return False

    def _check_connection_attempts(self, address: str) -> bool:
        """Check if connection attempts are suspicious."""
        attempts = self.connection_attempts[address]
        now = datetime.now()
        attempts['last_attempt'] = now
        
        if attempts['first_attempt'] is None:
            attempts['first_attempt'] = now
            attempts['count'] = 1
            return True
        
        time_since_first = now - attempts['first_attempt']
        if time_since_first < timedelta(minutes=1):
            attempts['count'] += 1
            if attempts['count'] > 5:  # More than 5 attempts in a minute
                self.blacklist[address] = now + self.blacklist_duration
                logger.warning(_("Blacklisted {0} for suspicious connection attempts").format(address), browser="NetworkHandler")
                return False
        else:
            # Reset counter after a minute
            attempts['first_attempt'] = now
            attempts['count'] = 1
        
        return True

    def _check_rate_limit(self, address: str) -> bool:
        """Check if a peer is exceeding rate limits."""
        state = self.connection_states.get(address, {})
        messages = state.get('message_count', 0)
        last_reset = state.get('rate_limit_reset')
        
        now = datetime.now()
        if last_reset is None or (now - last_reset) > timedelta(minutes=1):
            state['message_count'] = 0
            state['rate_limit_reset'] = now
            return True
        
        if messages >= self.rate_limit:
            logger.warning(_("Rate limit exceeded for {0}").format(address), browser="NetworkHandler")
            return False
        
        state['message_count'] = messages + 1
        return True

    def _check_message_size(self, address: str, size: int) -> bool:
        """Reject messages over `max_message_size`."""
        if size > self.max_message_size:
            logger.warning(_("Suspicious message size from {0}: {1} bytes").format(address, size), browser="NetworkHandler")
            return False
        
        return True 