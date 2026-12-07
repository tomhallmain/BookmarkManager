from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, Callable
import asyncio
import threading

from zeroconf import ServiceBrowser, Zeroconf, ServiceListener, ServiceInfo
import socket
# from nacl.public import PublicKey
# from nacl.encoding import Base64Encoder

from lib.logger import logger
from lib.translations import _
from bookmarks_manager.models.network.network_events import ServiceDiscoveredEvent


class NetworkServiceListener(ServiceListener):
    """Zeroconf calls add/remove/update on its own thread, and the stale
    cleanup runs on the service browser's loop; `_lock` guards `services`
    and `last_seen` against both and against readers on the Qt thread."""

    def __init__(self, discovery_handler: Callable[[ServiceDiscoveredEvent], None]):
        self._lock = threading.Lock()
        self.services: Dict[str, Dict] = {}
        self.last_seen: Dict[str, datetime] = {}  # name -> last seen timestamp
        self.stale_threshold = timedelta(minutes=5)
        self.discovery_handler = discovery_handler

    def add_service(self, zeroconf, type, name):
        try:
            info = zeroconf.get_service_info(type, name)
            if info:
                address = socket.inet_ntoa(info.addresses[0])
                properties = {
                    'address': address,
                    'port': info.port,
                    'name': name,
                    'public_key': info.properties.get(b'public_key', b'').decode(),
                    'last_updated': datetime.now()
                }
                with self._lock:
                    self.services[name] = properties
                    self.last_seen[name] = datetime.now()
                
                # Create and emit discovery event
                event = ServiceDiscoveredEvent(
                    name=name,
                    address=address,
                    port=info.port,
                    properties={k.decode(): v.decode() for k, v in info.properties.items()}
                )
                self.discovery_handler(event)
                
                logger.info(_("Discovered service: {0} at {1}").format(name, address), browser="ServiceBrowser")
        except Exception as e:
            logger.error(_("Error adding service {0}: {1}").format(name, e), browser="ServiceBrowser")

    def remove_service(self, zeroconf, type, name):
        try:
            with self._lock:
                removed = self.services.pop(name, None) is not None
                self.last_seen.pop(name, None)
            if removed:
                logger.info(_("Service removed: {0}").format(name), browser="ServiceBrowser")
        except Exception as e:
            logger.error(_("Error removing service {0}: {1}").format(name, e), browser="ServiceBrowser")

    def update_service(self, zeroconf, type, name):
        try:
            self.add_service(zeroconf, type, name)
        except Exception as e:
            logger.error(_("Error updating service {0}: {1}").format(name, e), browser="ServiceBrowser")

    def cleanup_stale_services(self):
        """Remove services that haven't been seen for a while."""
        now = datetime.now()
        with self._lock:
            stale_services = [
                name for name, last_seen in self.last_seen.items()
                if (now - last_seen) > self.stale_threshold
            ]
            for name in stale_services:
                self.services.pop(name, None)
                self.last_seen.pop(name, None)
        for name in stale_services:
            logger.info(_("Removing stale service: {0}").format(name), browser="ServiceBrowser")

    def snapshot(self) -> List[Dict]:
        """A copy of the known services, safe to iterate on any thread."""
        with self._lock:
            return [dict(service) for service in self.services.values()]


class ServiceBrowser:
    def __init__(self):
        self.services: Dict[str, Dict] = {}
        self.zeroconf = Zeroconf()
        self._discovery_handlers: List[Callable[[ServiceDiscoveredEvent], None]] = []
        self._cleanup_task = None
        self._is_running = False
        self.listener = None  # Initialize listener as None

    def add_discovery_handler(self, handler: Callable[[ServiceDiscoveredEvent], None]):
        """Add a handler for service discovery events"""
        self._discovery_handlers.append(handler)

    def _notify_discovery(self, event: ServiceDiscoveredEvent):
        """Notify all registered handlers of a service discovery event"""
        for handler in self._discovery_handlers:
            try:
                handler(event)
            except Exception as e:
                logger.error(_("Error in service discovery handler: {0}").format(e), browser="ServiceBrowser")

    async def start(self):
        """Start the service browser and its background tasks."""
        if self._is_running:
            return
        
        self._is_running = True
        self._start_cleanup_task()
        await self.start_browser()

    def _start_cleanup_task(self):
        """Start background cleanup task."""
        loop = asyncio.get_event_loop()
        self._cleanup_task = loop.create_task(self._cleanup_stale_services())

    async def _cleanup_stale_services(self):
        """Periodically clean up stale services."""
        while self._is_running:
            try:
                if self.listener:  # Check if listener exists
                    self.listener.cleanup_stale_services()
                await asyncio.sleep(60)  # Check every minute
            except Exception as e:
                logger.error(_("Error in cleanup task: {0}").format(e), browser="ServiceBrowser")
                await asyncio.sleep(60)

    async def stop(self):
        """Stop the service browser and its background tasks."""
        if not self._is_running:
            return
        
        self._is_running = False
        
        # Cancel cleanup task
        if self._cleanup_task:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
        
        # Clean up resources
        self.cleanup()

    async def start_browser(self):
        """Start browsing for services."""
        try:
            self.listener = NetworkServiceListener(self._notify_discovery)
            self.zeroconf.add_service_listener("_bookmarkmanager._tcp.local.", self.listener)
            logger.info(_("Service browser started"), browser="ServiceBrowser")
        except Exception as e:
            logger.error(_("Failed to start service browser: {0}").format(e), browser="ServiceBrowser")
            raise

    def cleanup(self):
        """Clean up resources."""
        if self.listener:
            try:
                self.zeroconf.remove_service_listener(self.listener)
            except Exception as e:
                logger.error(_("Error removing service listener: {0}").format(e), browser="ServiceBrowser")
        self.zeroconf.close()
        logger.info(_("Service browser cleaned up"), browser="ServiceBrowser")

    def get_available_services(self) -> List[Dict[str, Any]]:
        """Get list of available services."""
        if not self.listener:
            return []
        return self.listener.snapshot()

    def get_service_by_name(self, name: str) -> Optional[Dict]:
        """Get service information by name."""
        try:
            if not self.listener:
                return None
            with self.listener._lock:
                service = self.listener.services.get(name)
            return dict(service) if service else None
        except Exception as e:
            logger.error(_("Error getting service {0}: {1}").format(name, e), browser="ServiceBrowser")
            return None

    def stop_discovery(self):
        """Stop service discovery and clean up."""
        try:
            if self.listener:
                self.zeroconf.remove_service_listener(self.listener)
            self.zeroconf.close()
            logger.info(_("Service discovery stopped"), browser="ServiceBrowser")
        except Exception as e:
            logger.error(_("Error stopping service discovery: {0}").format(e), browser="ServiceBrowser")
            raise 