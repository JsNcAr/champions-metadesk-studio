"""Who may import whom.

The lists below are what still breaks the rules; they may only shrink. A new entry
means new code is reaching where it should not; a missing one means something was fixed,
so take it off the list.
"""

import ast
import unittest
from pathlib import Path

PACKAGE = "pokemon_champions_planning_tool"
ROOT = Path(__file__).resolve().parents[1] / "src" / PACKAGE


def _imports():
    """(module doing the import, module imported), both relative to the package."""
    for path in sorted(ROOT.rglob("*.py")):
        parts = path.relative_to(ROOT).with_suffix("").parts
        source = ".".join(parts)
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level:
                base = parts[: len(parts) - node.level]
                module = [*base, *((node.module or "").split(".") if node.module else [])]
                if node.module:
                    yield source, ".".join(module)
                else:                                   # ``from .. import name``
                    for alias in node.names:
                        yield source, ".".join([*module, alias.name])
            elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith(PACKAGE + "."):
                yield source, node.module.removeprefix(PACKAGE + ".")


def _view(module: str) -> str | None:
    parts = module.split(".")
    return parts[2] if parts[:2] == ["ui", "views"] and len(parts) > 2 else None


CROSS_VIEW: set[tuple[str, str]] = {
    ("ui.views.box.view", "ui.views.calc.state"),
    ("ui.views.calc.view", "ui.views.plans.model"),
    ("ui.views.calc.view", "ui.views.team.dialogs.item_picker"),
    ("ui.views.calc.view", "ui.views.team.dialogs.move_picker"),
    ("ui.views.meta.view", "ui.views.calc.rival_store"),
    ("ui.views.meta.view", "ui.views.calc.state"),
    ("ui.views.meta.view", "ui.views.plans.model"),
    ("ui.views.meta.view", "ui.views.settings.store"),
    ("ui.views.plans.dialogs", "ui.views.calc.state"),
    ("ui.views.plans.editor", "ui.views.calc.state"),
    ("ui.views.plans.flow_calc", "ui.views.calc.state"),
    ("ui.views.plans.flow_calc", "ui.views.calc.store"),
    ("ui.views.plans.flow_view", "ui.views.calc.state"),
    ("ui.views.plans.grid", "ui.views.calc.state"),
    ("ui.views.plans.grid", "ui.views.calc.store"),
    ("ui.views.plans.grid_view", "ui.views.calc.classes"),
    ("ui.views.plans.grid_view", "ui.views.calc.dialogs.team_matrix"),
    ("ui.views.plans.grid_view", "ui.views.calc.hit"),
    ("ui.views.plans.grid_view", "ui.views.calc.state"),
    ("ui.views.plans.model", "ui.views.calc.state"),
    ("ui.views.plans.pins", "ui.views.calc.hit"),
    ("ui.views.plans.pins", "ui.views.calc.state"),
    ("ui.views.plans.pins", "ui.views.calc.store"),
    ("ui.views.plans.report", "ui.views.calc.state"),
    ("ui.views.plans.store", "ui.views.calc.state"),
    ("ui.views.plans.view", "ui.views.calc.rival_store"),
    ("ui.views.plans.view", "ui.views.calc.state"),
    ("ui.views.team.view", "ui.views.calc.state"),
}
# The database migrations and the seed loader parse Showdown pastes.
INNER_LAYERS: set[tuple[str, str]] = {
    ("infrastructure.database.database", "services.showdown_service"),
    ("infrastructure.database.repositories.tournament", "services.showdown_service"),
}
UI_REPOSITORIES: set[str] = {
    "ui.catalogs",
    "ui.regulations",
}


class TestLayering(unittest.TestCase):
    def test_inner_layers_do_not_import_outer_ones(self):
        forbidden = {"domain": ("ui", "services", "infrastructure"), "services": ("ui",), "infrastructure": ("ui", "services")}
        found = {(s, t) for s, t in _imports() if t.split(".")[0] in forbidden.get(s.split(".")[0], ())}
        self.assertEqual(found, INNER_LAYERS)

    def test_views_do_not_import_each_other(self):
        found = {(s, t) for s, t in _imports() if _view(s) and _view(t) and _view(s) != _view(t)}
        self.assertEqual(found, CROSS_VIEW)

    def test_only_listed_ui_modules_use_the_repositories(self):
        found = {s for s, t in _imports()
                 if s.startswith("ui.") and t.startswith("infrastructure.database.repositories") and not s.endswith("store")}
        self.assertEqual(found, UI_REPOSITORIES)


if __name__ == "__main__":
    unittest.main()
