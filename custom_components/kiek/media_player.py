"""The TV as a Home Assistant media player."""
from __future__ import annotations

from typing import Any
from urllib.parse import quote, unquote, urlparse

import voluptuous as vol

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    BrowseMedia,
    MediaClass,
    MediaPlayerDeviceClass,
    MediaPlayerEnqueue,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    async_process_play_media_url,
)
try:  # Home Assistant 2025.2+: search in the media browser and for voice assistants
    from homeassistant.components.media_player import SearchMedia, SearchMediaQuery
except ImportError:  # older Home Assistant: no search
    SearchMedia = SearchMediaQuery = None
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import KiekError
from .const import HOME_SOURCE
from .entity import KiekEntity

SUPPORT = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.SEEK
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.VOLUME_STEP
    | MediaPlayerEntityFeature.VOLUME_MUTE
    | MediaPlayerEntityFeature.PLAY_MEDIA
    | MediaPlayerEntityFeature.MEDIA_ENQUEUE
    | MediaPlayerEntityFeature.CLEAR_PLAYLIST
    | MediaPlayerEntityFeature.SELECT_SOURCE
    | MediaPlayerEntityFeature.BROWSE_MEDIA
)
CAN_SEARCH = SearchMedia is not None and hasattr(MediaPlayerEntityFeature, "SEARCH_MEDIA")
if CAN_SEARCH:
    SUPPORT |= MediaPlayerEntityFeature.SEARCH_MEDIA
APPS_ID = "kiek://apps"
RECENT_ID = "kiek://recent"
YOUTUBE_ID = "kiek://youtube"


def _media_filter(item: BrowseMedia) -> bool:
    return item.media_content_type.startswith(("audio/", "video/", "image/"))


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([KiekMediaPlayer(entry.runtime_data)])

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "youtube_search",
        {vol.Required("query"): cv.string, vol.Optional("enqueue", default="play"): vol.In(["play", "next", "add"])},
        "async_youtube_search",
    )
    platform.async_register_entity_service("open_app", {vol.Required("app"): cv.string}, "async_open_app")
    platform.async_register_entity_service("open_url", {vol.Required("url"): cv.string}, "async_open_url")
    platform.async_register_entity_service(
        "type_text", {vol.Required("text"): cv.string, vol.Optional("enter", default=False): cv.boolean}, "async_type_text"
    )
    platform.async_register_entity_service("go_home", {}, "async_go_home")
    platform.async_register_entity_service(
        "sleep_timer", {vol.Required("minutes"): vol.All(vol.Coerce(float), vol.Range(min=0, max=1440))},
        "async_sleep_timer",
    )


class KiekMediaPlayer(KiekEntity, MediaPlayerEntity):
    _attr_name = None  # the device name
    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_media_image_remotely_accessible = True

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "media")
        self._last_pos = None  # (position, paused) of the last update
        self._pos_at = None

    # ------------------------------------------------------------ state
    @property
    def _s(self) -> dict:
        return self.coordinator.data or {}

    @property
    def _cec(self) -> bool:
        """The Pi can switch the TV on and off over HDMI-CEC."""
        cec = self._s.get("cec")
        return bool(self.coordinator.info.get("cec") if cec is None else cec)

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        # Off works without HDMI-CEC too: the Pi stops playback and blacks out the screen.
        return SUPPORT | MediaPlayerEntityFeature.TURN_ON | MediaPlayerEntityFeature.TURN_OFF

    @property
    def _playing(self) -> bool:
        return bool(self._s.get("player_ready") and not self._s.get("idle"))

    @property
    def _web(self) -> dict:
        """What plays on a website on the TV (Netflix, YouTube, Spotify ...), when the Pi can tell."""
        return (self._s.get("web_media") or {}) if self._s.get("screen") == "web" and not self._playing else {}

    @property
    def state(self) -> MediaPlayerState:
        if self._playing:
            return MediaPlayerState.PAUSED if self._s.get("paused") else MediaPlayerState.PLAYING
        if self._web:
            return MediaPlayerState.PAUSED if self._web.get("paused") else MediaPlayerState.PLAYING
        if self._s.get("screen_off") or (self._cec and self._s.get("tv_power") == "standby"):
            return MediaPlayerState.OFF
        if self._s.get("screen") == "web":
            return MediaPlayerState.ON
        return MediaPlayerState.IDLE

    def _app_for(self, url: str | None) -> str | None:
        host = (urlparse(url or "").hostname or "").removeprefix("www.")
        for app in self.coordinator.apps:
            app_host = (urlparse(app.get("url", "")).hostname or "").removeprefix("www.")
            if host and (host == app_host or host.endswith("." + app_host) or app_host.endswith("." + host)):
                return app["name"]
        return host or None

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        # Sound mode = the audio track, only offered when the video has more than one
        if len(self._audio_tracks) > 1:
            return SUPPORT | MediaPlayerEntityFeature.SELECT_SOUND_MODE
        return SUPPORT

    @property
    def _audio_tracks(self) -> list[dict]:
        return ((self._s.get("tracks") or {}).get("audio") or []) if self._playing else []

    @property
    def sound_mode(self) -> str | None:
        return next((t["label"] for t in self._audio_tracks if t.get("selected")), None)

    @property
    def sound_mode_list(self) -> list[str] | None:
        return [t["label"] for t in self._audio_tracks] or None

    @property
    def _spotify(self) -> bool:
        """Spotify Connect plays on the TV (picked from the Spotify app)."""
        return self._playing and self._s.get("source") == "spotify"

    @property
    def source(self) -> str | None:
        if self._spotify:
            return "Spotify"
        if self._s.get("screen") == "web":
            return self._app_for(self._s.get("web_url"))
        if not self._playing and self._s.get("screen") == "home":
            return HOME_SOURCE
        return None

    @property
    def source_list(self) -> list[str]:
        return [HOME_SOURCE] + [a["name"] for a in self.coordinator.apps]

    @property
    def media_content_type(self) -> MediaType | None:
        if self._spotify:
            return MediaType.MUSIC
        if self._web:
            return MediaType.VIDEO if self._web.get("has_video") else MediaType.MUSIC
        return MediaType.VIDEO if self._playing else None

    @property
    def media_title(self) -> str | None:
        if self._spotify:
            return (self._s.get("spotify") or {}).get("name") or self._s.get("title") or None
        if self._playing:
            return self._s.get("title") or None
        if self._s.get("screen") == "web":
            return self._web.get("title") or self._app_for(self._s.get("web_url"))
        return None

    @property
    def media_artist(self) -> str | None:
        if self._web:
            return self._web.get("artist") or None
        return self._s.get("artist") or None if self._spotify else None

    @property
    def media_album_name(self) -> str | None:
        if self._web:
            return self._web.get("album") or None
        return self._s.get("album") or None if self._spotify else None

    @property
    def media_image_url(self) -> str | None:
        if self._web:
            return self._web.get("artwork") or None
        return self._s.get("thumb") if self._playing else None

    @property
    def _media(self) -> dict:
        """Where the position and duration come from: the player or a website."""
        return self._s if self._playing else self._web

    @property
    def media_duration(self) -> int | None:
        d = self._media.get("duration")
        return int(d) if d else None

    @property
    def media_position(self) -> int | None:
        return int(self._media.get("position") or 0) if self._media else None

    @property
    def media_position_updated_at(self):
        return self._pos_at if self._media else None

    @property
    def volume_level(self) -> float | None:
        if not self._s.get("player_ready"):
            return None
        return max(0.0, min(1.0, (self._s.get("volume") or 0) / 100))

    @property
    def is_volume_muted(self) -> bool | None:
        return self._s.get("muted") if self._s.get("player_ready") else None

    @callback
    def _handle_coordinator_update(self) -> None:
        # Each update carries a freshly read position. Home Assistant counts forward
        # from media_position_updated_at, so restamp it whenever the position or the
        # pause state changes (also on resume, when the position itself is unchanged).
        pos = (self._media.get("position"), bool(self._media.get("paused")))
        if pos != self._last_pos:
            self._last_pos, self._pos_at = pos, dt_util.utcnow()
        super()._handle_coordinator_update()

    # ------------------------------------------------------------ commands
    async def _do(self, coro) -> None:
        try:
            await self._run(coro)
        except KiekError as err:
            raise HomeAssistantError(str(err)) from err

    async def async_turn_on(self) -> None:
        await self._do(self.client.tv_power("on"))

    async def async_turn_off(self) -> None:
        await self._do(self.client.tv_power("off"))

    async def async_media_play(self) -> None:
        await self._do(self.client.control("play"))

    async def async_media_pause(self) -> None:
        await self._do(self.client.control("pause"))

    async def async_media_stop(self) -> None:
        await self._do(self.client.home())

    async def async_media_next_track(self) -> None:
        await self._do(self.client.control("next"))

    async def async_media_previous_track(self) -> None:
        await self._do(self.client.control("prev"))

    async def async_media_seek(self, position: float) -> None:
        await self._do(self.client.control("seekto", position))

    async def async_set_volume_level(self, volume: float) -> None:
        await self._do(self.client.control("volume", round(volume * 100)))

    async def async_volume_up(self) -> None:
        await self._do(self.client.key("volup"))

    async def async_volume_down(self) -> None:
        await self._do(self.client.key("voldown"))

    async def async_mute_volume(self, mute: bool) -> None:
        if bool(self._s.get("muted")) != mute:
            await self._do(self.client.control("mute"))

    async def async_select_sound_mode(self, sound_mode: str) -> None:
        track = next((t for t in self._audio_tracks if t["label"] == sound_mode), None)
        if track is None:
            raise HomeAssistantError(f"No audio track called {sound_mode!r}")
        await self._do(self.client.control("set_audio", track["id"]))

    async def async_clear_playlist(self) -> None:
        await self._do(self.client.control("clear"))

    async def async_select_source(self, source: str) -> None:
        if source == HOME_SOURCE:
            await self._do(self.client.home())
        else:
            await self._do(self.client.open_app(source))

    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, enqueue: MediaPlayerEnqueue | None = None, **kwargs: Any
    ) -> None:
        if media_source.is_media_source_id(media_id):
            # Home Assistant media, text-to-speech, cameras ...: the Pi fetches it from Home Assistant
            item = await media_source.async_resolve_media(self.hass, media_id, self.entity_id)
            media_id = async_process_play_media_url(self.hass, item.url)
        if media_id.startswith(APPS_ID + "/"):
            await self._do(self.client.open_app(unquote(media_id.removeprefix(APPS_ID + "/"))))
            return
        if media_id.startswith(RECENT_ID + "/"):
            await self._do(self.client.play_history(int(media_id.removeprefix(RECENT_ID + "/"))))
            return
        mode = {MediaPlayerEnqueue.ADD: "queue", MediaPlayerEnqueue.NEXT: "next"}.get(enqueue, "now")
        await self._do(self.client.cast(media_id, mode))

    # ------------------------------------------------------------ media browser
    async def async_browse_media(self, media_content_type: MediaType | str | None = None,
                                 media_content_id: str | None = None) -> BrowseMedia:
        if media_content_id and media_source.is_media_source_id(media_content_id):
            return await media_source.async_browse_media(self.hass, media_content_id, content_filter=_media_filter)
        if media_content_id == APPS_ID:
            await self.coordinator.async_refresh_apps()
            return BrowseMedia(
                media_class=MediaClass.DIRECTORY, media_content_id=APPS_ID, media_content_type="apps",
                title="Apps", can_play=False, can_expand=True, children_media_class=MediaClass.APP,
                children=[
                    BrowseMedia(media_class=MediaClass.APP, media_content_id=f"{APPS_ID}/{quote(a['name'])}",
                                media_content_type="app", title=a["name"], can_play=True, can_expand=False,
                                thumbnail=self.client.base + a["icon"] if str(a.get("icon", "")).startswith("/") else None)
                    for a in self.coordinator.apps
                ],
            )
        if media_content_id == YOUTUBE_ID:
            return self._youtube_folder([])
        if media_content_id == RECENT_ID:
            try:
                items = await self.client.history()
            except KiekError as err:
                raise HomeAssistantError(str(err)) from err
            return BrowseMedia(
                media_class=MediaClass.DIRECTORY, media_content_id=RECENT_ID, media_content_type="recent",
                title="Recently played", can_play=False, can_expand=True, children_media_class=MediaClass.VIDEO,
                children=[
                    BrowseMedia(media_class=MediaClass.APP if i["kind"] == "site" else MediaClass.VIDEO,
                                media_content_id=f"{RECENT_ID}/{i['index']}", media_content_type="video",
                                title=i.get("title") or i["url"], can_play=True, can_expand=False,
                                thumbnail=i.get("thumb"))
                    for i in items
                ],
            )
        children = [
            BrowseMedia(media_class=MediaClass.DIRECTORY, media_content_id=APPS_ID, media_content_type="apps",
                        title="Apps", can_play=False, can_expand=True),
            BrowseMedia(media_class=MediaClass.DIRECTORY, media_content_id=RECENT_ID, media_content_type="recent",
                        title="Recently played", can_play=False, can_expand=True),
        ]
        if CAN_SEARCH:
            children.append(self._youtube_folder(None))
        try:
            ha_media = await media_source.async_browse_media(self.hass, None, content_filter=_media_filter)
            if ha_media.children:
                children.extend(ha_media.children)
        except Exception:  # noqa: BLE001 - media sources are optional
            pass
        return BrowseMedia(
            media_class=MediaClass.DIRECTORY, media_content_id="kiek://root", media_content_type="",
            title="Kiek", can_play=False, can_expand=True, children=children,
        )

    @staticmethod
    def _youtube_folder(children: list[BrowseMedia] | None) -> BrowseMedia:
        """The YouTube folder: the media browser shows a search box for it."""
        kwargs = dict(media_class=MediaClass.DIRECTORY, media_content_id=YOUTUBE_ID, media_content_type="youtube",
                      title="Search YouTube", can_play=False, can_expand=True, children=children,
                      children_media_class=MediaClass.VIDEO)
        try:
            return BrowseMedia(**kwargs, can_search=True, search_media_classes=[MediaClass.VIDEO])
        except TypeError:  # Home Assistant without search boxes in the media browser
            return BrowseMedia(**kwargs)

    async def async_search_media(self, query: SearchMediaQuery) -> SearchMedia:
        """Search YouTube; results play with play_media (the media id is the video link)."""
        try:
            results = await self.client.youtube_results(query.search_query, 10)
        except KiekError as err:
            raise HomeAssistantError(str(err)) from err
        return SearchMedia(result=[
            BrowseMedia(media_class=MediaClass.VIDEO, media_content_id=r["url"], media_content_type=MediaType.VIDEO,
                        title=" - ".join(x for x in (r.get("title"), r.get("channel")) if x) or r["url"],
                        can_play=True, can_expand=False, thumbnail=r.get("thumb"))
            for r in results
        ])

    # ------------------------------------------------------------ extra actions
    async def async_youtube_search(self, query: str, enqueue: str = "play") -> None:
        await self._do(self.client.youtube(query, {"next": "next", "add": "queue"}.get(enqueue, "now")))

    async def async_open_app(self, app: str) -> None:
        await self._do(self.client.open_app(app))

    async def async_open_url(self, url: str) -> None:
        await self._do(self.client.open_url(url))

    async def async_type_text(self, text: str, enter: bool = False) -> None:
        await self._do(self.client.type_text(text, enter))

    async def async_go_home(self) -> None:
        await self._do(self.client.home())

    async def async_sleep_timer(self, minutes: float) -> None:
        await self._do(self.client.sleep_timer(minutes))
