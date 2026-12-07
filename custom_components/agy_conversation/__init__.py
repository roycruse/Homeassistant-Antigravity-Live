"""The Home Assistant Antigravity Live integration."""

from __future__ import annotations

from homeassistant.components import panel_custom
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .live import async_register_live_views

PLATFORMS: list[Platform] = [Platform.CONVERSATION]
PANEL_URL_PATH = "agy-live-setup"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Antigravity Conversation & Live from a config entry."""
    async_register_live_views(hass)
    domain_data = hass.data.setdefault(DOMAIN, {})
    if not domain_data.get("panel_registered"):
        await panel_custom.async_register_panel(
            hass,
            webcomponent_name="agy-live-panel",
            frontend_url_path=PANEL_URL_PATH,
            sidebar_title="Antigravity Live",
            sidebar_icon="mdi:microphone-message",
            module_url="/agy-live/panel.js",
            require_admin=False,
        )
        domain_data["panel_registered"] = True
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
