"""Constants for the WGDashboard Monitor integration."""

DOMAIN = "wgdashboard_monitor"
WS_PEERS = f"{DOMAIN}/peers"

CONF_HOST = "host"
CONF_API_KEY = "api_key"
CONF_CONFIG_NAME = "config_name"
CONF_VERIFY_SSL = "verify_ssl"
CONF_SCAN_INTERVAL = "scan_interval"

# Data source: the existing WGDashboard REST API, or WireGuard read directly
# from an OpenWrt router over SSH (no WGDashboard needed).
CONF_SOURCE = "source"
SOURCE_WGDASHBOARD = "wgdashboard"
SOURCE_OPENWRT = "openwrt"

# OpenWrt (SSH) source
CONF_PORT = "port"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_SSH_KEY = "ssh_key"

DEFAULT_SOURCE = SOURCE_WGDASHBOARD
DEFAULT_CONFIG_NAME = "wg0"
DEFAULT_SCAN_INTERVAL = 15  # seconds
DEFAULT_VERIFY_SSL = True
DEFAULT_PORT = 22
DEFAULT_USERNAME = "root"

# WGDashboard considers a peer "online" if its last handshake is recent.
# WireGuard peers re-handshake roughly every 2 minutes when active, so
# anything older than this is treated as disconnected.
HANDSHAKE_TIMEOUT_SECONDS = 180

API_HEADER_KEY = "wg-dashboard-apikey"
