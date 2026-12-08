import os
import json
import logging
import shutil
from dotenv import load_dotenv
from model import PlaylistManager, RefreshInfo
from utils import mount_library

logger = logging.getLogger(__name__)

class Config:
    # Base path for the project directory
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

    # File paths relative to the script's directory
    config_file = os.path.join(BASE_DIR, "config", "device.json")

    # File path for storing the current image being displayed
    current_image_file = os.path.join(BASE_DIR, "static", "images", "current_image.png")

    # Directory path for storing plugin instance images
    plugin_image_dir = os.path.join(BASE_DIR, "static", "images", "plugins")

    @staticmethod
    def default_config():
        """Return the baseline device configuration for missing keys."""
        return {
            "name": "InkyPi",
            "display_type": "inky",
            "resolution": [800, 480],
            "orientation": "horizontal",
            "startup": True,
            "plugin_cycle_interval_seconds": 3600,
            "timezone": "America/New_York",
            "time_format": "12h",
            "inverted_image": False,
            "log_system_stats": False,
            "image_settings": {
                "saturation": 1.0,
                "brightness": 1.0,
                "sharpness": 1.0,
                "contrast": 1.0
            },
            "playlist_config": {
                "playlists": [],
                "active_playlist": None
            },
            "refresh_info": {
                "refresh_time": None,
                "image_hash": None,
                "refresh_type": None,
                "plugin_id": None
            },
            # Reed-switch hardware settings; what each mount shows is in "mounts".
            "mount_startup_playlists": {
                "enabled": False
            },
            "library": [],
            "mounts": {}
        }

    def __init__(self):
        self.config = self.read_config()
        self.plugins_list = self.read_plugins_list()
        self.playlist_manager = self.load_playlist_manager()
        self.refresh_info = self.load_refresh_info()
        self.migrate_mounts()

    def migrate_mounts(self):
        """Move old mount -> playlist assignments to the Library + mounts (once)."""
        changes = mount_library.migrate(self.config)
        if not changes:
            return
        for line in changes:
            logger.info("Mount migration: %s", line)
        backup = self.config_file + ".bak-before-library"
        try:
            if os.path.exists(self.config_file) and not os.path.exists(backup):
                shutil.copy2(self.config_file, backup)
        except OSError as e:
            logger.warning(f"Could not back up {self.config_file} before migrating mounts: {e}")
        self.write_config()

    @classmethod
    def _merge_defaults(cls, defaults, config):
        """Recursively merge config values over defaults."""
        if not isinstance(config, dict):
            return defaults

        merged = {}
        for key, default_value in defaults.items():
            value = config.get(key)
            if isinstance(default_value, dict):
                merged[key] = cls._merge_defaults(default_value, value if isinstance(value, dict) else {})
            else:
                merged[key] = default_value if value is None else value

        for key, value in config.items():
            if key not in merged:
                merged[key] = value

        return merged

    def read_config(self):
        """Reads the device config JSON file and returns it as a dictionary."""
        logger.debug(f"Reading device config from {self.config_file}")
        try:
            with open(self.config_file) as f:
                config = json.load(f)
        except (json.JSONDecodeError, FileNotFoundError) as e:
            logger.warning(f"Failed to read config file: {e}. Using empty config.")
            config = {}

        config = self._merge_defaults(self.default_config(), config)

        logger.debug("Loaded config:\n%s", json.dumps(config, indent=3))

        return config

    def read_plugins_list(self):
        """Reads the plugin-info.json config JSON from each plugin folder. Excludes the base plugin."""
        # Iterate over all plugin folders
        plugins_list = []
        for plugin in sorted(os.listdir(os.path.join(self.BASE_DIR, "plugins"))):
            plugin_path = os.path.join(self.BASE_DIR, "plugins", plugin)
            if os.path.isdir(plugin_path) and plugin != "__pycache__":
                # Check if the plugin-info.json file exists
                plugin_info_file = os.path.join(plugin_path, "plugin-info.json")
                if os.path.isfile(plugin_info_file):
                    logger.debug(f"Reading plugin info from {plugin_info_file}")
                    with open(plugin_info_file) as f:
                        plugin_info = json.load(f)
                    plugins_list.append(plugin_info)

        return plugins_list

    def write_config(self):
        """Updates the cached config from the model objects and writes to the config file."""
        logger.debug(f"Writing device config to {self.config_file}")
        self.update_value("playlist_config", self.playlist_manager.to_dict())
        self.update_value("refresh_info", self.refresh_info.to_dict())
        tmp_file = self.config_file + ".tmp"
        with open(tmp_file, 'w') as outfile:
            json.dump(self.config, outfile, indent=4)
            outfile.flush()
            os.fsync(outfile.fileno())
        os.replace(tmp_file, self.config_file)

    def get_config(self, key=None, default=None):
        """Gets the value of a specific configuration key or returns the entire config if none provided."""
        if key is not None:
            return self.config.get(key, default)
        return self.config

    def get_plugins(self):
        """Returns the list of plugin configurations."""
        return self.plugins_list

    def get_plugin(self, plugin_id):
        """Finds and returns a plugin config by its ID."""
        return next((plugin for plugin in self.plugins_list if plugin['id'] == plugin_id), None)

    def get_resolution(self):
        """Returns the display resolution as a tuple (width, height) from the configuration."""
        resolution = self.get_config("resolution")
        width, height = resolution
        return (int(width), int(height))

    def update_config(self, config):
        """Updates the config with the new values provided and writes to the config file."""
        self.config.update(config)
        self.write_config()

    def update_value(self, key, value, write=False):
        """Updates a specific key in the configuration with a new value and optionally writes it to the config file."""
        self.config[key] = value
        if write:
            self.write_config()

    def load_env_key(self, key):
        """Loads an environment variable using dotenv and returns its value."""
        load_dotenv(override=True)
        return os.getenv(key)

    def load_playlist_manager(self):
        """Loads the playlist manager object from the config."""
        playlist_manager = PlaylistManager.from_dict(self.get_config("playlist_config"))
        if not playlist_manager.playlists:
            playlist_manager.add_default_playlist()
        return playlist_manager

    def load_refresh_info(self):
        """Loads the refresh information from the config."""
        return RefreshInfo.from_dict(self.get_config("refresh_info"))

    def get_playlist_manager(self):
        """Returns the playlist manager."""
        return self.playlist_manager

    def get_refresh_info(self):
        """Returns the refresh information."""
        return self.refresh_info
