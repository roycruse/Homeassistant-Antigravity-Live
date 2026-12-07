"""Conversation platform for Home Assistant Antigravity Live."""

from __future__ import annotations

import logging
from typing import Literal

import aiohttp

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_TOKEN,
    CONF_URL,
    CONF_VOICE_MODE,
    DEFAULT_URL,
    DEFAULT_VOICE_MODE,
    DOMAIN,
    REQUEST_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Antigravity conversation entity."""
    async_add_entities([AgyConversationEntity(config_entry)])


class AgyConversationEntity(conversation.ConversationEntity):
    """Home Assistant ConversationEntity backed by the local AGY CLI bridge."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, entry: ConfigEntry) -> None:
        """Initialize the conversation entity."""
        self._entry = entry
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Antigravity Live",
            manufacturer="Google Antigravity",
            model="AGY CLI Bridge",
            entry_type=dr.DeviceEntryType.SERVICE,
        )

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Return supported languages."""
        return MATCH_ALL

    def _get_opt(self, key: str, default):
        if key in self._entry.options:
            return self._entry.options[key]
        return self._entry.data.get(key, default)

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Send the user's message to the local AGY bridge and return the reply."""
        base_url = str(self._get_opt(CONF_URL, DEFAULT_URL)).rstrip("/")
        token = str(self._get_opt(CONF_TOKEN, ""))
        voice_mode = bool(self._get_opt(CONF_VOICE_MODE, DEFAULT_VOICE_MODE))

        session = async_get_clientsession(self.hass)
        payload = {
            "text": user_input.text,
            "ha_conversation_id": chat_log.conversation_id or user_input.conversation_id,
            "voice_mode": voice_mode,
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        speech: str
        try:
            async with session.post(
                f"{base_url}/chat",
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status == 401:
                    speech = "Antigravity bridge authentication failed. Check the bearer token."
                elif resp.status != 200:
                    body = await resp.text()
                    _LOGGER.error("AGY bridge HTTP %s: %s", resp.status, body[:300])
                    speech = f"Antigravity bridge returned HTTP error {resp.status}."
                else:
                    data = await resp.json()
                    speech = str(data.get("speech") or data.get("raw") or "Done.")
        except TimeoutError:
            speech = "Sorry, Antigravity took too long to reply. Try asking again or check the bridge log."
        except aiohttp.ClientError as err:
            _LOGGER.error("Cannot reach AGY bridge at %s: %s", base_url, err)
            speech = "I couldn't reach the Antigravity bridge. Make sure Terminal & SSH and the bridge are running."
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("Unexpected error talking to AGY bridge: %s", err)
            speech = "Sorry, something went wrong talking to Antigravity."

        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(
                agent_id=self.entity_id,
                content=speech,
            )
        )
        result = conversation.async_get_result_from_chat_log(user_input, chat_log)
        lowered = (user_input.text or "").strip().lower()
        stop_phrases = (
            "goodbye",
            "bye",
            "that's all",
            "thats all",
            "stop listening",
            "end conversation",
        )
        result.continue_conversation = not any(p in lowered for p in stop_phrases)
        return result
