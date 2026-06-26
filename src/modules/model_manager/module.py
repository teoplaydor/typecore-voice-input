"""Model-manager module: a tray submenu to pick the active ASR model.

Renders a "Модель ▸" submenu listing every model from the registry with
conditional quality/speed metrics. Clicking one hot-swaps the shared
`app.transcriber` to it (loaded in the background; the current model keeps
working until the new one is ready).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from core.base_module import BaseModule, MenuItem
from core.logger import get_logger
from core.models import ModelSpec

if TYPE_CHECKING:
    from core.app import App


log = get_logger(__name__)


def _bars(n: int, total: int = 5) -> str:
    n = max(0, min(total, int(n)))
    return "●" * n + "○" * (total - n)


class ModelManagerModule(BaseModule):
    name = "model_manager"
    description = "Pick the active speech-recognition model from the tray"

    def __init__(self, app: "App") -> None:
        super().__init__(app)

    @property
    def transcriber(self):
        return self.app.transcriber

    # ---- tray menu --------------------------------------------------------

    def get_menu_items(self) -> list[MenuItem]:
        # Only show models whose files are actually bundled/present. In the full
        # build that's all of them; in the GigaAM-only minimal build, just one.
        present = [s for s in self.transcriber.available_models()
                   if self.transcriber.is_present(s.id)]
        if len(present) <= 1:
            # Nothing to switch between — don't clutter the tray with a submenu.
            return []
        children: list[MenuItem] = [self._model_item(s) for s in present]
        children.append(MenuItem(
            "  точн = точность RU · скор = скорость",
            action=None,
        ))
        return [MenuItem("Модель  ▸", submenu=children)]

    def _model_item(self, spec: ModelSpec) -> MenuItem:
        present = self.transcriber.is_present(spec.id)
        metrics = f"точн {_bars(spec.quality)} · скор {_bars(spec.speed)}"
        suffix = "" if present else "  — нет файлов"
        label = f"{spec.label}   {metrics}{suffix}"
        return MenuItem(
            label,
            action=(lambda sid=spec.id: self._on_select(sid)) if present else None,
            checked=(lambda sid=spec.id: self.transcriber.active_model_id == sid),
            radio=True,
        )

    # ---- actions ----------------------------------------------------------

    def _on_select(self, model_id: str) -> None:
        spec = next((m for m in self.transcriber.available_models() if m.id == model_id), None)
        if spec is None:
            return
        if self.transcriber.active_model_id == model_id and self.transcriber.is_ready:
            return
        if self.transcriber.is_switching:
            self.app.notify("TypeCore", "Подождите — модель ещё переключается…")
            return
        log.info("User selected model %s", model_id)
        self.app.notify("TypeCore", f"Загружаю модель: {spec.label}…")
        started = self.transcriber.switch_model(model_id, on_done=self._on_switched)
        if started:
            self.app.tray.refresh_menu()

    def _on_switched(self, ok: bool, spec: ModelSpec, err: str | None) -> None:
        if ok:
            log.info("Model switched to %s", spec.id)
            self.app.notify("TypeCore", f"Активна модель: {spec.label}")
        else:
            log.warning("Model switch to %s failed: %s", spec.id, err)
            self.app.notify("TypeCore", f"Не удалось загрузить {spec.label}: {err}")
        try:
            self.app.tray.refresh_menu()
        except Exception:
            pass

    # ---- status -----------------------------------------------------------

    def get_status(self) -> str:
        spec = self.transcriber.active_spec
        name = spec.label if spec else self.transcriber.active_model_id
        if self.transcriber.is_switching:
            return f"model: {name} (переключение…)"
        try:
            if self.transcriber.is_ready:
                return f"model: {name} · {self.transcriber.describe()}"
        except Exception:
            pass
        return f"model: {name}"


def get_module() -> type[BaseModule]:
    return ModelManagerModule
