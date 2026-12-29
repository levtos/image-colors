"""Set up and change picture sources."""

from __future__ import annotations

import base64
import math
import shutil
import uuid
from pathlib import Path
from typing import Any

import probatio as vol
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
from homeassistant.util.ssl import get_default_no_verify_context

from .const import (
    CONF_FINGERPRINT,
    CONF_FOLDER_ID,
    CONF_INTERVAL,
    CONF_MODE,
    CONF_SOURCE_TYPE,
    CONF_TV_ENTITY,
    DOMAIN,
    FOLDER_INTERVAL_DEFAULT,
    FOLDER_INTERVAL_MAX,
    FOLDER_INTERVAL_MIN,
    MARGIN_KEYS,
    MODE_LOOP,
    MODE_ONCE,
    PC_INTERVAL_DEFAULT,
    SOURCE_FOLDER,
    SOURCE_PC,
    SOURCE_TV,
    TV_INTERVAL_DEFAULT,
    TV_INTERVAL_MAX,
    TV_INTERVAL_MIN,
    WEBOSTV_DOMAIN,
)
from .folder import (
    PENDING_IMPORTS,
    FolderSource,
    ImportRequest,
    import_dir,
    list_import_directories,
    staging_dir,
)
from .folder_store import thumbnails
from .pairing import new_code, pairing_data
from .protocol import format_code
from .raster import contact_sheet
from .source import margins_from
from .tv_client import CaptureError, async_read_fingerprint

CONF_NAME = "name"
CONF_UPLOAD = "upload"
CONF_DIRECTORY = "directory"
CONF_DISABLED = "disabled"
CONF_PAGE = "page"
CONF_NEXT = "next"
PAGE_SIZE = 30


def seconds(minimum: int, maximum: int) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=1,
            unit_of_measurement="s",
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def margin_fields(values: dict[str, Any]) -> dict[vol.Marker, Any]:
    percent = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0,
            max=90,
            step=0.1,
            unit_of_measurement="%",
            mode=selector.NumberSelectorMode.BOX,
        )
    )
    return {
        vol.Required(key, default=values.get(key, 0)): percent for key in MARGIN_KEYS
    }


def margins_are_valid(user_input: dict[str, Any]) -> bool:
    try:
        margins_from(user_input)
    except ValueError:
        return False
    return True


def mode_selector() -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[MODE_LOOP, MODE_ONCE], translation_key=CONF_MODE
        )
    )


async def async_source_fields(hass: HomeAssistant) -> dict[vol.Marker, Any]:
    """Offer a ZIP upload and the directories waiting for import."""
    fields: dict[vol.Marker, Any] = {
        vol.Optional(CONF_UPLOAD): selector.FileSelector(
            selector.FileSelectorConfig(accept=".zip")
        )
    }
    if directories := await hass.async_add_executor_job(
        list_import_directories, import_dir(hass)
    ):
        fields[vol.Optional(CONF_DIRECTORY)] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=directories, mode=selector.SelectSelectorMode.DROPDOWN
            )
        )
    return fields


def _stage_upload(hass: HomeAssistant, file_id: str, target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    with process_uploaded_file(hass, file_id) as uploaded:
        return Path(shutil.move(uploaded, target / f"{uuid.uuid4().hex}.zip"))


def one_source_chosen(user_input: dict[str, Any]) -> bool:
    return bool(user_input.get(CONF_UPLOAD)) != bool(user_input.get(CONF_DIRECTORY))


async def async_import_request(
    hass: HomeAssistant, user_input: dict[str, Any], folder_id: str
) -> ImportRequest:
    """Turn the chosen ZIP or directory into an import job."""
    if file_id := user_input.get(CONF_UPLOAD):
        path = await hass.async_add_executor_job(
            _stage_upload, hass, file_id, staging_dir(hass, folder_id)
        )
        return ImportRequest(path, is_zip=True)
    directories = await hass.async_add_executor_job(
        list_import_directories, import_dir(hass)
    )
    if user_input[CONF_DIRECTORY] not in directories:
        raise ValueError("unknown directory")
    return ImportRequest(import_dir(hass) / user_input[CONF_DIRECTORY], is_zip=False)


def tv_name(hass: HomeAssistant, entity: er.RegistryEntry) -> str:
    state = hass.states.get(entity.entity_id)
    return (state.name if state else None) or entity.original_name or "TV"


def live_schema(values: dict[str, Any], default_interval: int) -> vol.Schema:
    """Interval and margins of a live source."""
    return vol.Schema(
        {
            vol.Required(
                CONF_INTERVAL, default=values.get(CONF_INTERVAL, default_interval)
            ): seconds(TV_INTERVAL_MIN, TV_INTERVAL_MAX),
            **margin_fields(values),
        }
    )


class ImageColorsConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    _name = ""
    _code = ""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ImageColorsOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["tv", "pc", "folder"])

    async def async_step_pc(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create the source, then show the code for the Windows program."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if name := user_input[CONF_NAME].strip():
                code = new_code()
                # The code has to work while it is shown, so it is stored first.
                return self.async_create_entry(
                    title=name,
                    data={CONF_SOURCE_TYPE: SOURCE_PC, **pairing_data(code)},
                    description="pc",
                    description_placeholders={"code": format_code(code)},
                )
            errors[CONF_NAME] = "name_missing"
        schema = vol.Schema({vol.Required(CONF_NAME): selector.TextSelector()})
        return self.async_show_form(step_id="pc", data_schema=schema, errors=errors)

    async def async_step_tv(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            registry = er.async_get(self.hass)
            entity = registry.async_get(user_input[CONF_TV_ENTITY])
            webostv = (
                self.hass.config_entries.async_get_entry(entity.config_entry_id)
                if entity and entity.config_entry_id
                else None
            )
            if entity is None or webostv is None or webostv.domain != WEBOSTV_DOMAIN:
                errors["base"] = "not_a_tv"
            else:
                await self.async_set_unique_id(f"tv_{webostv.entry_id}")
                self._abort_if_unique_id_configured()
                try:
                    fingerprint = await async_read_fingerprint(
                        webostv.data["host"], get_default_no_verify_context()
                    )
                except CaptureError:
                    errors["base"] = "cannot_connect"
                else:
                    name = user_input.get(CONF_NAME, "").strip()
                    return self.async_create_entry(
                        title=name or f"{tv_name(self.hass, entity)} Bildfarben",
                        data={
                            CONF_SOURCE_TYPE: SOURCE_TV,
                            CONF_TV_ENTITY: entity.id,
                            CONF_FINGERPRINT: fingerprint.hex(),
                        },
                    )

        schema = vol.Schema(
            {
                vol.Required(CONF_TV_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        filter={"integration": WEBOSTV_DOMAIN, "domain": "media_player"}
                    )
                ),
                vol.Optional(CONF_NAME): selector.TextSelector(),
            }
        )
        return self.async_show_form(step_id="tv", data_schema=schema, errors=errors)

    async def async_step_folder(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        values: dict[str, Any] = user_input or {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            if not name:
                errors[CONF_NAME] = "name_missing"
            elif not one_source_chosen(user_input):
                errors["base"] = "choose_one_source"
            elif not margins_are_valid(user_input):
                errors["base"] = "margins_too_large"
            else:
                folder_id = uuid.uuid4().hex
                try:
                    request = await async_import_request(
                        self.hass, user_input, folder_id
                    )
                except OSError, ValueError:
                    errors["base"] = "upload_failed"
                else:
                    pending = self.hass.data.setdefault(PENDING_IMPORTS, {})
                    pending[folder_id] = request
                    return self.async_create_entry(
                        description="folder",
                        title=name,
                        data={
                            CONF_SOURCE_TYPE: SOURCE_FOLDER,
                            CONF_FOLDER_ID: folder_id,
                        },
                        options={
                            CONF_INTERVAL: int(user_input[CONF_INTERVAL]),
                            CONF_MODE: user_input[CONF_MODE],
                            **{key: user_input[key] for key in MARGIN_KEYS},
                        },
                    )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=values.get(CONF_NAME, vol.UNDEFINED)
                ): selector.TextSelector(),
                **await async_source_fields(self.hass),
                vol.Required(
                    CONF_INTERVAL,
                    default=values.get(CONF_INTERVAL, FOLDER_INTERVAL_DEFAULT),
                ): seconds(FOLDER_INTERVAL_MIN, FOLDER_INTERVAL_MAX),
                vol.Required(
                    CONF_MODE, default=values.get(CONF_MODE, MODE_LOOP)
                ): mode_selector(),
                **margin_fields(values),
            }
        )
        return self.async_show_form(step_id="folder", data_schema=schema, errors=errors)


class ImageColorsOptionsFlow(OptionsFlow):
    _page = 0
    _shown: tuple[str, ...] = ()
    _code = ""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self.config_entry.data[CONF_SOURCE_TYPE] == SOURCE_TV:
            return await self.async_step_tv()
        if self.config_entry.data[CONF_SOURCE_TYPE] == SOURCE_PC:
            return await self.async_step_pc()
        return self.async_show_menu(
            step_id="init",
            menu_options=["settings", "add_pictures", "choose_pictures"],
        )

    async def async_step_pc(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="pc", menu_options=["pc_settings", "pc_pair"]
        )

    def _folder(self) -> FolderSource | None:
        return getattr(self.config_entry, "runtime_data", None)

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        options = self.config_entry.options
        if user_input is not None:
            if name := user_input[CONF_NAME].strip():
                self.hass.config_entries.async_update_entry(
                    self.config_entry, title=name
                )
                return self.async_create_entry(
                    data={
                        **options,
                        CONF_INTERVAL: int(user_input[CONF_INTERVAL]),
                        CONF_MODE: user_input[CONF_MODE],
                    }
                )
            errors[CONF_NAME] = "name_missing"

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=self.config_entry.title
                ): selector.TextSelector(),
                vol.Required(
                    CONF_INTERVAL,
                    default=options.get(CONF_INTERVAL, FOLDER_INTERVAL_DEFAULT),
                ): seconds(FOLDER_INTERVAL_MIN, FOLDER_INTERVAL_MAX),
                vol.Required(
                    CONF_MODE, default=options.get(CONF_MODE, MODE_LOOP)
                ): mode_selector(),
            }
        )
        return self.async_show_form(
            step_id="settings", data_schema=schema, errors=errors
        )

    async def async_step_add_pictures(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        source = self._folder()
        if source is None:
            return self.async_abort(reason="not_loaded")
        if source.importing:
            return self.async_abort(reason="import_running")
        errors: dict[str, str] = {}
        if user_input is not None:
            if not one_source_chosen(user_input):
                errors["base"] = "choose_one_source"
            else:
                try:
                    request = await async_import_request(
                        self.hass, user_input, source.folder_id
                    )
                except OSError, ValueError:
                    errors["base"] = "upload_failed"
                else:
                    source.async_start_import(request)
                    return self.async_abort(reason="import_started")
        return self.async_show_form(
            step_id="add_pictures",
            data_schema=vol.Schema(await async_source_fields(self.hass)),
            errors=errors,
        )

    async def async_step_choose_pictures(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        source = self._folder()
        if source is None:
            return self.async_abort(reason="not_loaded")
        if source.importing:
            return self.async_abort(reason="import_running")
        if source.unreadable:
            return self.async_abort(reason="unreadable")
        if not source.pictures:
            return self.async_abort(reason="no_pictures")
        pages = math.ceil(len(source.pictures) / PAGE_SIZE)
        if pages == 1:
            return await self.async_step_pictures()
        if user_input is not None:
            self._page = int(user_input[CONF_PAGE]) - 1
            return await self.async_step_pictures()
        schema = vol.Schema(
            {
                vol.Required(CONF_PAGE, default=1): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=pages,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="choose_pictures",
            data_schema=schema,
            description_placeholders={"pages": str(pages)},
        )

    async def async_step_pictures(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        source = self._folder()
        if source is None:
            return self.async_abort(reason="not_loaded")
        # An import started meanwhile would overwrite the selection.
        if source.importing:
            return self.async_abort(reason="import_running")
        if user_input is not None:
            # The pictures that were on screen, even if the folder changed since.
            await source.async_set_enabled(
                set(self._shown), set(user_input.get(CONF_DISABLED, []))
            )
            if not user_input.get(CONF_NEXT):
                return self.async_create_entry(data=dict(self.config_entry.options))
            self._page += 1
        pages = math.ceil(len(source.pictures) / PAGE_SIZE)
        start = self._page * PAGE_SIZE
        page = source.pictures[start : start + PAGE_SIZE]
        self._shown = tuple(picture.name for picture in page)

        previews = await self.hass.async_add_executor_job(
            thumbnails, source.folder, page
        )
        sheet = await self.hass.async_add_executor_job(
            contact_sheet, previews, start + 1
        )
        fields: dict[vol.Marker, Any] = {
            # Optional, so that unticking everything is not undone by a default.
            vol.Optional(
                CONF_DISABLED,
                description={
                    "suggested_value": [p.name for p in page if not p.enabled]
                },
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        selector.SelectOptionDict(
                            value=picture.name, label=f"{number} · {picture.name}"
                        )
                        for number, picture in enumerate(page, start + 1)
                    ],
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            )
        }
        if self._page + 1 < pages:
            fields[vol.Required(CONF_NEXT, default=False)] = selector.BooleanSelector()
        return self.async_show_form(
            step_id="pictures",
            data_schema=vol.Schema(fields),
            description_placeholders={
                "page": str(self._page + 1),
                "pages": str(pages),
                "sheet": "data:image/jpeg;base64,"
                + base64.b64encode(sheet).decode("ascii"),
            },
        )

    async def async_step_tv(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._live_step("tv", TV_INTERVAL_DEFAULT, user_input)

    async def async_step_pc_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self._live_step("pc_settings", PC_INTERVAL_DEFAULT, user_input)

    @callback
    def _live_step(
        self,
        step_id: str,
        default_interval: int,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        values = dict(self.config_entry.options)
        if user_input is not None:
            user_input[CONF_INTERVAL] = int(user_input[CONF_INTERVAL])
            if margins_are_valid(user_input):
                return self.async_create_entry(data=user_input)
            errors["base"] = "margins_too_large"
            values = user_input
        return self.async_show_form(
            step_id=step_id,
            data_schema=live_schema(values, default_interval),
            errors=errors,
        )

    async def async_step_pc_pair(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm that the paired program is disconnected."""
        if user_input is None:
            return self.async_show_form(step_id="pc_pair", data_schema=vol.Schema({}))
        code = new_code()
        entry = self.config_entry
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, **pairing_data(code)}
        )
        return self.async_show_form(
            step_id="pc_code",
            data_schema=vol.Schema({}),
            description_placeholders={"code": format_code(code)},
        )

    async def async_step_pc_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The new code is already valid; this only closes the dialog."""
        return self.async_create_entry(data=dict(self.config_entry.options))
