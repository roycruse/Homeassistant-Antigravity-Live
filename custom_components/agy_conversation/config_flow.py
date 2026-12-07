"""Config flow for Home Assistant Antigravity Live."""

from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_GEMINI_API_KEY,
    CONF_TOKEN,
    CONF_URL,
    CONF_VOICE_MODE,
    DEFAULT_URL,
    DEFAULT_VOICE_MODE,
    DOMAIN,
)


async def _validate_bridge(hass, url: str, token: str) -> str | None:
    """Validate connectivity to the AGY bridge. Returns error key or None."""
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            f"{url.rstrip('/')}/health",
            headers={"Authorization": f"Bearer {token}"},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status == 401:
                return "invalid_auth"
            if resp.status != 200:
                return "cannot_connect"
            data = await resp.json()
            if data.get("status") != "ok":
                return "cannot_connect"
    except Exception:  # noqa: BLE001
        return "cannot_connect"
    return None


class AgyConversationConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Home Assistant Antigravity Live."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            err = await _validate_bridge(
                self.hass, user_input[CONF_URL], user_input[CONF_TOKEN]
            )
            if err:
                errors["base"] = err
            else:
                return self.async_create_entry(
                    title="Antigravity Live",
                    data=user_input,
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_URL, default=DEFAULT_URL): str,
                vol.Required(CONF_TOKEN): str,
                vol.Optional(CONF_GEMINI_API_KEY, default=""): str,
                vol.Required(CONF_VOICE_MODE, default=DEFAULT_VOICE_MODE): bool,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry):
        """Return options flow."""
        return AgyConversationOptionsFlow()


class AgyConversationOptionsFlow(OptionsFlow):
    """Handle options flow for Home Assistant Antigravity Live."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Manage the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            err = await _validate_bridge(
                self.hass, user_input[CONF_URL], user_input[CONF_TOKEN]
            )
            if err:
                errors["base"] = err
            else:
                return self.async_create_entry(title="", data=user_input)

        cur_url = self.config_entry.options.get(
            CONF_URL, self.config_entry.data.get(CONF_URL, DEFAULT_URL)
        )
        cur_tok = self.config_entry.options.get(
            CONF_TOKEN, self.config_entry.data.get(CONF_TOKEN, "")
        )
        cur_key = self.config_entry.options.get(
            CONF_GEMINI_API_KEY, self.config_entry.data.get(CONF_GEMINI_API_KEY, "")
        )
        cur_voice = self.config_entry.options.get(
            CONF_VOICE_MODE,
            self.config_entry.data.get(CONF_VOICE_MODE, DEFAULT_VOICE_MODE),
        )

        schema = vol.Schema(
            {
                vol.Required(CONF_URL, default=cur_url): str,
                vol.Required(CONF_TOKEN, default=cur_tok): str,
                vol.Optional(CONF_GEMINI_API_KEY, default=cur_key): str,
                vol.Required(CONF_VOICE_MODE, default=cur_voice): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
