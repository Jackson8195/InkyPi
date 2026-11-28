# app_registry.py

import os
import importlib
import logging
import threading
from utils.app_utils import resolve_path
from pathlib import Path

logger = logging.getLogger(__name__)
PLUGINS_DIR = 'plugins'

# Plugins are registered at startup but only imported the first time they are used.
# Importing all ~20 plugins up front took ~6 s warm (more at boot) on a Pi Zero 2 W,
# while a battery wake cycle only ever needs the one plugin it displays.
PLUGIN_CONFIGS = {}   # plugin_id -> plugin-info config, for every valid plugin
PLUGIN_CLASSES = {}   # plugin_id -> plugin instance, filled on first use
_load_lock = threading.Lock()


def load_plugins(plugins_config):
    """Register every valid plugin without importing it."""
    plugins_module_path = Path(resolve_path(PLUGINS_DIR))
    for plugin in plugins_config:
        plugin_id = plugin.get('id')
        if plugin.get("disabled", False):
            logging.info(f"Plugin {plugin_id} is disabled, skipping.")
            continue

        plugin_dir = plugins_module_path / plugin_id
        if not plugin_dir.is_dir():
            logging.error(f"Could not find plugin directory {plugin_dir} for '{plugin_id}', skipping.")
            continue

        module_path = plugin_dir / f"{plugin_id}.py"
        if not module_path.is_file():
            logging.error(f"Could not find module path {module_path} for '{plugin_id}', skipping.")
            continue

        PLUGIN_CONFIGS[plugin_id] = plugin


def _instantiate(plugin_id):
    plugin = PLUGIN_CONFIGS.get(plugin_id)
    if plugin is None:
        return None
    module_name = f"plugins.{plugin_id}.{plugin_id}"
    try:
        module = importlib.import_module(module_name)
    except ImportError as e:
        logging.error(f"Failed to import plugin module {module_name}: {e}")
        return None
    plugin_class = getattr(module, plugin.get("class"), None)
    if not plugin_class:
        logging.error(f"Plugin module {module_name} has no class '{plugin.get('class')}'")
        return None
    return plugin_class(plugin)


def get_plugin_instance(plugin_config):
    plugin_id = plugin_config.get("id")
    instance = PLUGIN_CLASSES.get(plugin_id)
    if instance is None:
        with _load_lock:
            instance = PLUGIN_CLASSES.get(plugin_id)
            if instance is None:
                instance = _instantiate(plugin_id)
                if instance is not None:
                    PLUGIN_CLASSES[plugin_id] = instance

    if instance:
        return instance
    else:
        raise ValueError(f"Plugin '{plugin_id}' is not registered.")
