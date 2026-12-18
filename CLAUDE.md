# CLAUDE.md

Read `AGENTS.md` and `CONSTRAINTS.md` in full before planning or writing any code.

- **Canonical Engineering Rules & Repo Map:** [AGENTS.md](./AGENTS.md)
- **Compact Multi-Agent Context Pack:** [PROJECT_CONTEXT.md](./PROJECT_CONTEXT.md)
- **Live Project Status & Blockers:** [STATUS.md](./STATUS.md)
- **Mechanically Enforced Quality Bar:** [CONSTRAINTS.md](./CONSTRAINTS.md) — **Do not weaken it to make a change pass.**
- **Master V1 Specification:** [SPEC.md](./SPEC.md)
- **Decision & Assumption Register:** [DECISIONS.md](./DECISIONS.md)
- **End-to-End Flows:** [FLOW.md](./FLOW.md)
- **Module DAG & Build Order:** [spec/capability-map.md](./spec/capability-map.md)
- **Visual Design Tokens (UI/Dashboard):** [DESIGN.md](./DESIGN.md)
- **Active Plan & Tasks:** [tasks/plan.md](./tasks/plan.md) and [tasks/todo.md](./tasks/todo.md)

## Quick Reminders
1. Never bypass the Hexagonal boundary (`domain/` has zero I/O imports; `services/` imports only `domain/` and `ports/`).
2. Never use `float` for USD spend calculations; use integer micro-USD (`1 USD = 1_000_000`) or `Decimal`.
3. Every non-trivial concurrency, isolation, or parsing decision requires a fresh-context adversarial review (`doubt-driven-development`) or a failing reproduction test first (`test-driven-development`).
4. Run `make check-fast` after every edit and `make test` before completing any task.
