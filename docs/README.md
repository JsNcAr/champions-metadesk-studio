# Documentation Index

This folder contains the architecture, requirements, data model, and planning documents for Champions MetaDesk Studio. The root [README.md](../README.md) is the main project documentation covering application setup, key features, interface options, and build instructions.

## How The Docs Fit Together

- [Project Vision and Scope](vision-scope.md) describes the product direction.
- [Functional Requirements](functional-requirements.md) defines the features the GUI should support.
- [User Stories](user-stories.md) translates those features into user-facing behavior.
- [Product Roadmap](roadmap.md) orders the work into practical phases.
- [Architecture Notes](architecture.md) explains the simple Python structure the project should follow.
- [Data Model](data-model.md) outlines the core entities.
- [Integration Notes](integrations.md) covers PokéAPI, SQLite, and export concerns.
- [Testing Strategy](testing-strategy.md) describes the validation approach.
- [Code Health](code-health.md) is the analysis of complexity, state handling and performance, with a rework backlog.
- [Packaging and Building Executables](building.md) covers the `flet build` release path and the older `flet pack` and Docker routes.
- [Releasing](releasing.md) is the step-by-step for publishing a version and writing its release notes.
- [Design references](design/README.md) credits the external design the Calc view's layout drew on.

## Current Implementation Status

The application is a Flet desktop GUI (with browser and CLI fallback modes) backed by SQLite via SQLModel, with six sections: Box, Teams, Meta, Calc, Plans and Settings. Phases 0–18 of the [roadmap](roadmap.md) are complete. `architecture.md` describes the current `ui/` package and backend layers.

## Recommended Reading Order

1. Start with [Project Vision and Scope](vision-scope.md).
2. Read [Functional Requirements](functional-requirements.md) and [User Stories](user-stories.md).
3. Review [Architecture Notes](architecture.md) and [Data Model](data-model.md).
4. Use [Product Roadmap](roadmap.md) to understand the build sequence.
